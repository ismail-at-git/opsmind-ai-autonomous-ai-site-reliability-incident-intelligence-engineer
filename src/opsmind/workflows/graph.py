"""The investigation graph. Code decides what runs next and when to stop; models only answer.

    plan -> logs, metrics, changes, research -> analyse -> verify -> advise -> publish
                        ^                                    |
                        +------- one follow-up round --------+

If code finds one safe simulated change, the run then waits for a person:

    publish -> decide (interrupt) -> act -> finalize

The saved state holds identifiers, short summaries and model answers. Raw evidence stays in the
ledger. Each step can run again after a crash without repeating its effects.
"""

import asyncio
import logging
import time
from typing import Annotated, Any, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncConnection

from opsmind.domain import evidence as e
from opsmind.domain.actions import ActionRecord, ProposalBody, propose
from opsmind.domain.export import RunSettings
from opsmind.domain.investigation import (
    AdviceAnswer,
    AnalysisAnswer,
    EvidenceNote,
    PlanAnswer,
    Recommendation,
    Report,
    ReviewAnswer,
    SingleAnswer,
    TimelineEntry,
)
from opsmind.models.gateway import FailureCode, ModelError, ModelGateway, Prompt
from opsmind.persistence import actions
from opsmind.persistence import evidence as ledger
from opsmind.persistence import investigations as store
from opsmind.tools.broker import MAX_CALLS, ToolBroker
from opsmind.worker.context import JobContext
from opsmind.worker.describe import describe
from opsmind.workflows import policy, prompts, verify
from opsmind.workflows.policy import BRANCH, Task
from opsmind.workflows.render import Item, redact, table

logger = logging.getLogger(__name__)

# Measured with gemini-helium on the free tier: 34 to more than 60 seconds for one analysis.
ACTIVE_SECONDS = 600
ATTEMPT_SECONDS = 90  # some answers never come, so give up and ask once more
MODEL_SECONDS = 200
KEPT_FOR_CHANGE_DETAILS = 2
KEPT_FOR_RUNBOOKS = 1
KEPT_FOR_MESSAGES = 6
MAX_ROUNDS = 2

LIMITATIONS = [
    "The data is synthetic.",
    "Confidence is a set of rules applied by code. It is not a probability.",
    "An AI wrote the hypotheses. Code checked the quotes, numbers, order of events and references; "
    "it cannot check whether the reasoning is right.",
]


def merge[T](old: dict[str, T], new: dict[str, T]) -> dict[str, T]:
    return {**old, **new}


def add_new(old: list[str], new: list[str]) -> list[str]:
    return [*old, *(item for item in new if item not in old)]


class State(TypedDict, total=False):
    round: int
    tasks: Annotated[dict[str, dict[str, Any]], merge]  # every task ever allowed, by key
    pending: list[str]  # keys of the tasks for this round
    branches: Annotated[dict[str, str], merge]
    warnings: Annotated[list[str], add_new]
    analysis: dict[str, Any] | None
    review: dict[str, Any] | None
    advice: dict[str, Any] | None
    problems: list[str]
    follow_up: bool
    stopped: str | None  # why the AI part ended early
    proposed: bool


class BranchInput(TypedDict):
    round: int
    branch: str
    tasks: list[dict[str, Any]]


class Unavailable(Exception):
    """No model could be used before any reasoning happened."""

    def __init__(self, code: FailureCode, wait: float | None) -> None:
        super().__init__(code.value)
        self.code = code
        self.wait = wait


class Investigation:
    def __init__(
        self,
        context: JobContext,
        gateway: ModelGateway,
        broker: ToolBroker,
        run: ledger.RunScope,
        settings: RunSettings,
        reported: str,
    ) -> None:
        self.context = context
        self.gateway = gateway
        self.broker = broker
        self.run = run
        self.settings = settings
        self.profile = settings.profile
        self.reported = redact(reported)
        self.scope = policy.Scope(
            run.service, run.services, run.window, self.reported if settings.memory else None
        )
        self.ends = time.monotonic() + ACTIVE_SECONDS
        self.used: set[UUID] = set()  # evidence saved or being collected
        self.left_out = False

    # Helpers

    async def items(self) -> list[Item]:
        async with self.context.queue.database.tenant(self.context.job.tenant_id) as connection:
            return await store.load_items(connection, self.context.job.run_id)

    async def note(self, key: str, component: str, type_: str, summary: str) -> None:
        await self.context.queue.record(self.context.job, key, component, type_, summary[:500])

    async def ask[T: BaseModel](self, name: str, schema: type[T], data: list[tuple[str, str]]) -> T:
        await self.context.check()
        left = self.ends - time.monotonic()
        if left <= 1:
            raise ModelError(FailureCode.TIMEOUT)
        prompt = prompts.load(name)
        meter = store.CallMeter(self.context.queue, self.context.job, name, prompt.version)
        answer = await self.gateway.generate_structured(
            schema, Prompt(prompt.text, data), min(left, MODEL_SECONDS), meter, ATTEMPT_SECONDS
        )
        return answer.value

    def incident(self) -> tuple[str, str]:
        window = self.run.window
        return "incident", (
            f"Service: {self.run.service}\n"
            f"Services in scope: {', '.join(self.run.services)}\n"
            f"Window: {window.start:%Y-%m-%d %H:%M} to {window.end:%Y-%m-%d %H:%M} UTC\n"
            f"Reported by a person: {self.reported}"
        )

    # Steps

    async def plan(self, state: State) -> State:
        if self.profile == "single":
            tasks = policy.fixed_checks(self.scope, self.reported)
            await self.note("plan", "planner", "planned", f"Using {len(tasks)} fixed checks.")
            return self._scheduled(1, tasks)
        basic = policy.basic_checks(self.scope)
        listed = "\n".join(f"- {task.tool}: {task.question}" for task in basic)
        try:
            answer = await self.ask("plan", PlanAnswer, [self.incident(), ("basic checks", listed)])
        except ModelError as error:
            raise Unavailable(error.code, error.wait) from None
        kept = KEPT_FOR_CHANGE_DETAILS + KEPT_FOR_RUNBOOKS + KEPT_FOR_MESSAGES
        room = MAX_CALLS - kept - len(basic)
        decision = policy.decide(answer.checks, self.scope, [task.key for task in basic], room)
        refused = f" Refused {len(decision.refused)}." if decision.refused else ""
        await self.note(
            "plan",
            "planner",
            "planned",
            f"{answer.summary} Running {len(basic)} basic checks and {len(decision.allowed)} "
            f"proposed ones.{refused}",
        )
        planned = self._scheduled(1, [*basic, *decision.allowed])
        planned["warnings"] = [f"Refused a proposed check. {reason}" for reason in decision.refused]
        return planned

    @staticmethod
    def _scheduled(number: int, tasks: list[Task]) -> State:
        return {
            "round": number,
            "tasks": {task.key: task.model_dump() for task in tasks},
            "pending": [task.key for task in tasks],
            "follow_up": False,
        }

    @staticmethod
    def dispatch(state: State) -> list[Send] | str:
        """One branch per kind of source. Only branches with work are started and waited for."""
        groups: dict[str, list[dict[str, Any]]] = {}
        for key in state["pending"]:
            task = state["tasks"][key]
            groups.setdefault(BRANCH[task["tool"]], []).append(task)
        if not groups:
            return "analyse"
        return [
            Send("collect", {"round": state["round"], "branch": branch, "tasks": tasks})
            for branch, tasks in groups.items()
        ]

    async def collect(self, work: BranchInput) -> State:
        """Run one branch. If it breaks, the others continue and the report says so."""
        name = f"{work['round']}:{work['branch']}"
        try:
            for raw in work["tasks"]:
                task = Task.model_validate(raw)
                result = await self._collect_one(task.tool, _request(task))
                if isinstance(result.data, e.LogSummary):
                    await self._read_messages(_request(task), result.data)
                if isinstance(result.data, e.Changes):
                    for change in result.data.changes[-KEPT_FOR_CHANGE_DETAILS:]:
                        await self._collect_one(
                            "get_change_diff", e.GetChangeDiff(change_id=change.id)
                        )
        except (ValueError, KeyError) as error:
            logger.error("branch %s failed: %s", name, type(error).__name__)
            await self.note(f"branch:{name}", work["branch"], "branch_failed", "This part failed.")
            return {
                "branches": {name: "failed"},
                "warnings": [f"The {work['branch']} part failed, so its evidence is missing."],
            }
        warnings = [f"The limit of {MAX_CALLS} checks was reached, so some were left out."]
        return {"branches": {name: "done"}, "warnings": warnings if self.left_out else []}

    async def _read_messages(self, asked: e.Request, summary: e.LogSummary) -> None:
        if not isinstance(asked, e.SummarizeLogs) or asked.window != self.scope.window:
            return
        routine = verify.routine_codes(await self.items(), asked.service)
        for request in policy.messages_to_read(summary, routine, self.scope, asked.service):
            await self._collect_one("search_logs", request)

    async def _collect_one(self, tool: str, request: e.Request) -> e.ToolResult:
        if isinstance(request, e.SearchDocs):
            chosen = {"mode": self.settings.search_mode, "rerank": self.settings.rerank}
            request = request.model_copy(update=chosen)
        identifier = ledger.evidence_id(self.context.job.run_id, tool, request)
        known = {item.id: item for item in await self.items()}
        if identifier in known:  # collected before a restart
            return known[identifier].result
        # Nothing is awaited here, so two branches cannot take the same last place.
        self.used |= known.keys()
        if identifier not in self.used and len(self.used) >= MAX_CALLS:
            self.left_out = True
            return e.failure("budget_exhausted")
        self.used.add(identifier)
        await self.context.check()
        started = time.monotonic()
        result = await self.broker.call(tool, request)
        duration = round((time.monotonic() - started) * 1000)
        item = ledger.Collected(tool, request, result, duration)

        async def save(connection: AsyncConnection) -> None:
            await ledger.save_evidence(connection, self.context.job, self.run, item)

        await self.context.queue.record(
            self.context.job,
            f"evidence:{identifier}",
            tool,
            "evidence_collected",
            describe(tool, result),
            save,
        )
        return result

    async def analyse(self, state: State) -> State:
        items = await self.items()
        data = [self.incident(), ("evidence", table(items))]
        if self.profile == "single":
            return await self._analyse_alone(data)
        if state.get("problems"):
            data.append(("problems in your earlier answer", "\n".join(state["problems"])))
        try:
            answer = await self.ask("analyse", AnalysisAnswer, data)
        except ModelError as error:
            if state.get("analysis"):  # keep the first round's result
                return {
                    "stopped": error.code.value,
                    "warnings": ["The second analysis failed, so this is the first one."],
                }
            return {"stopped": error.code.value, "analysis": None}
        await self.note(
            f"analysis:{state['round']}",
            "analyst",
            "analysed",
            f"Compared {len(answer.hypotheses)} possible causes. {answer.summary}",
        )
        return {"analysis": answer.model_dump(), "review": None}

    async def _analyse_alone(self, data: list[tuple[str, str]]) -> State:
        try:
            answer = await self.ask("single", SingleAnswer, data)
        except ModelError as error:
            return {"stopped": error.code.value, "analysis": None}
        await self.note("analysis:1", "analyst", "analysed", answer.analysis.summary)
        return {
            "analysis": answer.analysis.model_dump(),
            "review": answer.review.model_dump(),
            "advice": answer.advice.model_dump(),
            "warnings": ["One AI call did everything, so its review of itself is not independent."],
        }

    async def check(self, state: State) -> State:
        """Objective checks, then one opinion from a reviewer, then the decision to go on."""
        if state.get("analysis") is None or state.get("stopped"):
            return {"follow_up": False}
        analysis = AnalysisAnswer.model_validate(state["analysis"])
        items = await self.items()
        update: State = {"follow_up": False}
        review = verify.NOT_REVIEWED
        if state.get("review"):
            review = ReviewAnswer.model_validate(state["review"])
        else:
            try:
                review = await self.ask("review", ReviewAnswer, self._for_review(analysis, items))
                update["review"] = review.model_dump()
            except ModelError as error:
                update["stopped"] = error.code.value
                update["warnings"] = ["The review failed, so the confidence stays low."]
        impact, hypotheses = verify.assess(analysis, review, items, self.run.service)
        diagnosis, confidence = verify.conclude(analysis, hypotheses)
        claims = [*impact, *(claim for h in hypotheses for claim in h.claims)]
        good = sum(claim.holds for claim in claims)
        await self.note(
            f"check:{state['round']}",
            "checker",
            "checked",
            f"{good} of {len(claims)} claims match their evidence. "
            f"Confidence: {confidence.value.replace('_', ' ')}.",
        )
        if (
            diagnosis.value == "probable_cause"
            or self.profile == "single"
            or state["round"] >= MAX_ROUNDS
            or update.get("stopped")
        ):
            return update
        # The one follow-up round: new checks, corrections, or both.
        room = MAX_CALLS - KEPT_FOR_RUNBOOKS - len(items)
        decision = policy.decide(analysis.follow_up, self.scope, state["tasks"], room)
        problems = verify.problems_of(impact, hypotheses)
        if (
            not decision.allowed
            and good == len(claims)
            and not verify.needs_a_source(analysis, hypotheses)
        ):
            return update
        await self.note(
            "follow_up",
            "checker",
            "follow_up",
            f"One more round: {len(decision.allowed)} new checks to settle what is still open.",
        )
        return {
            **update,
            **self._scheduled(state["round"] + 1, decision.allowed),
            "follow_up": True,
            "problems": problems[:20],
        }

    def _for_review(self, analysis: AnalysisAnswer, items: list[Item]) -> list[tuple[str, str]]:
        """The reviewer sees the claims and the evidence, not the analyst's conclusion."""
        rows = [
            f"H{n}: {h.title}. {h.mechanism}" for n, h in enumerate(analysis.hypotheses, start=1)
        ]
        rows += [
            f"{label} ({claim.relation}, {claim.evidence}): {claim.statement}"
            for label, claim in verify.label_claims(analysis)
        ]
        return [self.incident(), ("evidence", table(items)), ("work to review", "\n".join(rows))]

    @staticmethod
    def after_check(state: State) -> str:
        return "again" if state.get("follow_up") else "advise"

    async def advise(self, state: State) -> State:
        if state.get("analysis") is None or state.get("advice") or state.get("stopped"):
            return {}
        report = await self._report(state)
        # The runbook's limits and warnings have to be known before anything is recommended.
        cause = report.hypotheses[0].title if report.hypotheses else self.reported
        words = " ".join([*_error_codes(await self.items(), self.run.window), cause])
        await self._collect_one("search_docs", e.SearchDocs(query=words[:400], limit=3))
        findings = [f"Diagnosis: {report.diagnosis.value}, {report.confidence.value}."]
        findings += [
            f"{h.label} ({h.confidence.value}): {h.title}. {h.mechanism}" for h in report.hypotheses
        ]
        findings += [f"Unknown: {gap.label}: {gap.note}" for gap in report.gaps]
        data = [
            self.incident(),
            ("findings", "\n".join(findings)),
            ("evidence", table(await self.items())),
        ]
        try:
            answer = await self.ask("advise", AdviceAnswer, data)
        except ModelError as error:
            return {
                "stopped": error.code.value,
                "warnings": ["No recommendations could be written."],
            }
        return {"advice": answer.model_dump()}

    async def _report(self, state: State) -> Report:
        items = await self.items()
        async with self.context.queue.database.tenant(self.context.job.tenant_id) as connection:
            usage = await store.usage(connection, self.context.job.run_id)
        analysis = (
            AnalysisAnswer.model_validate(state["analysis"])
            if state.get("analysis")
            else AnalysisAnswer(
                summary="The AI analysis did not finish. The collected evidence is available.",
                impact=[],
                hypotheses=[],
                conclusion="inconclusive",
                follow_up=[],
            )
        )
        review = (
            ReviewAnswer.model_validate(state["review"])
            if state.get("review")
            else verify.NOT_REVIEWED
        )
        impact, hypotheses = verify.assess(analysis, review, items, self.run.service)
        diagnosis, confidence = verify.conclude(analysis, hypotheses)
        recommendations, warnings = self._recommendations(state, items)
        return Report(
            service=self.run.service,
            window_start=self.run.window.start,
            window_end=self.run.window.end,
            reported=self.reported,
            profile=self.profile,
            diagnosis=diagnosis,
            confidence=confidence,
            summary=analysis.summary,
            impact=impact,
            hypotheses=hypotheses,
            gaps=_gaps(items),
            recommendations=recommendations,
            warnings=add_new(state.get("warnings", []), warnings),
            rounds=state.get("round", 1),
            usage=usage,
            limitations=LIMITATIONS,
            timeline=_timeline(items, self.run.window),
        )

    @staticmethod
    def _recommendations(state: State, items: list[Item]) -> tuple[list[Recommendation], list[str]]:
        """Advice that names evidence which does not exist is dropped, and the report says so."""
        if not state.get("advice"):
            return [], []
        labels = {item.label for item in items}
        answers = AdviceAnswer.model_validate(state["advice"]).recommendations
        good = [a for a in answers if a.evidence and set(a.evidence) <= labels]
        dropped = len(answers) - len(good)
        return (
            [Recommendation(**a.model_dump()) for a in good],
            [f"Left out {dropped} recommendations without valid evidence."] if dropped else [],
        )

    async def publish(self, state: State) -> State:
        report = await self._report(state)
        body = await self._proposal(state, report)
        report.stage = "preliminary" if body else "final"

        async def save(connection: AsyncConnection) -> None:
            await store.save_report(connection, self.context.job, report)
            if body:
                await actions.save_proposal(connection, self.context.job, body)

        titles = report.hypotheses[0].title if report.hypotheses else "none"
        summary = (
            f"Probable cause: {titles}."
            if report.diagnosis.value == "probable_cause"
            else f"Inconclusive. Leading possibility: {titles}."
        )
        await self.context.queue.record(
            self.context.job, "report", "report", "report_published", summary[:500], save
        )
        return {"proposed": body is not None}

    async def _proposal(self, state: State, report: Report) -> ProposalBody | None:
        if state.get("stopped"):
            return None
        results = [item.result for item in await self.items()]
        return propose(report.diagnosis, report.hypotheses, results, self.run.service)

    @staticmethod
    def after_publish(state: State) -> str:
        return "decide" if state.get("proposed") else END

    @staticmethod
    async def decide(_: State) -> State:
        """Stops here until the job is claimed again. The decision itself is in the database."""
        interrupt("approval")
        return {}

    async def act(self, _: State) -> State:
        """Apply the change if it was approved, then measure. A repeat finds the work done."""
        queue, job = self.context.queue, self.context.job
        await queue.save(job, lambda connection: actions.carry_out(connection, job))
        record = await self._action()
        done = "Changed the simulation" if record.outcome == "applied" else "Nothing was changed"
        await self.note("action", "action", f"change_{record.outcome}", f"{done}. {record.reason}")
        if record.outcome == "applied":
            await queue.save(job, lambda connection: actions.measure(connection, job, self.run))
            record = await self._action()
            values = [
                f"{m.metric} {m.during:g} to {m.after:g} {m.unit}"
                for m in record.measured or []
                if m.after is not None
            ]
            await self.note(
                "measured",
                "action",
                "measured",
                f"Afterwards: {record.recovery.replace('_', ' ')}. {', '.join(values)}",
            )
        return {}

    async def _action(self) -> ActionRecord:
        async with self.context.queue.database.tenant(self.context.job.tenant_id) as connection:
            record = await actions.for_run(connection, self.context.job.run_id)
        if record is None:
            raise RuntimeError("the proposal is missing")
        return record

    async def finalize(self, state: State) -> State:
        record = await self._action()
        report = await self._report(state)
        report.stage = "final"
        report.action = record.for_report()
        report.recovery = record.recovery
        if record.decided_at:
            report.timeline.append(
                TimelineEntry(
                    at=record.decided_at,
                    event=f"A person {record.decision} the proposed simulated change.",
                    evidence=None,
                )
            )

        async def save(connection: AsyncConnection) -> None:
            await store.save_final_report(connection, self.context.job, report)

        await self.context.queue.record(
            self.context.job, "final_report", "report", "report_published", "Final report.", save
        )
        return {}


def _request(task: Task) -> e.Request:
    return e.TOOL_REQUESTS[task.tool].model_validate(task.request)


def _error_codes(items: list[Item], window: e.Window) -> list[str]:
    codes = {
        group.error_code
        for item in items
        if isinstance(item.result.data, e.LogSummary) and _is_during(item, window)
        for group in item.result.data.groups
        if group.level == "ERROR" and group.error_code
    }
    return sorted(codes)[:3]


def _is_during(item: Item, window: e.Window) -> bool:
    return e.Window.model_validate(item.request["window"]) == window


def _timeline(items: list[Item], window: e.Window) -> list[TimelineEntry]:
    """What the evidence dates exactly. Nothing here was written by a model."""
    found = [
        TimelineEntry(at=window.start, event="Start of the reported window.", evidence=None),
        TimelineEntry(at=window.end, event="End of the reported window.", evidence=None),
    ]
    for item in items:
        data = item.result.data
        if isinstance(data, e.Changes):
            found += [
                TimelineEntry(
                    at=change.started_at,
                    event=f"{change.id}: {change.change_type} of {change.service}. "
                    f"{change.summary}.",
                    evidence=item.label,
                )
                for change in data.changes
            ]
        elif isinstance(data, e.LogSummary) and _is_during(item, window):
            first: dict[str, Any] = {}
            for group in data.groups:
                code = group.error_code or "error"
                if group.level == "ERROR":
                    first[code] = min(first.get(code, group.first_at), group.first_at)
            found += [
                TimelineEntry(
                    at=at,
                    event=f"First {code} in the logs of {item.request['service']}.",
                    evidence=item.label,
                )
                for code, at in first.items()
            ]
    return sorted(found, key=lambda entry: entry.at)


def _gaps(items: list[Item]) -> list[EvidenceNote]:
    notes = []
    for item in items:
        subject = " ".join(
            str(part) for part in (item.request.get("service"), item.request.get("metric")) if part
        )
        name = f"{item.tool.replace('_', ' ')} {subject}".strip()
        if item.result.status is e.ResultStatus.ERROR:
            notes.append(EvidenceNote(label=item.label, note=f"{name} failed."))
        elif item.result.status is e.ResultStatus.UNAVAILABLE:
            notes.append(EvidenceNote(label=item.label, note=f"{name} was not available."))
        for gap in item.result.gaps:
            notes.append(
                EvidenceNote(
                    label=item.label,
                    note=f"{name}: not recorded from {gap.start:%H:%M} to {gap.end:%H:%M} UTC "
                    f"({gap.reason}).",
                )
            )
    return notes


def build(work: Investigation, checkpointer: Any) -> Any:
    graph = StateGraph(State)
    steps: dict[str, Any] = {
        "plan": work.plan,
        "collect": work.collect,
        "analyse": work.analyse,
        "check": work.check,
        "advise": work.advise,
        "publish": work.publish,
        "decide": work.decide,
        "act": work.act,
        "finalize": work.finalize,
        # Has no effect. It lets both rounds use the same dispatch rule.
        "again": _nothing,
    }
    for name, step in steps.items():
        graph.add_node(name, step)
    targets = ["collect", "analyse"]
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", work.dispatch, targets)
    graph.add_conditional_edges("again", work.dispatch, targets)
    graph.add_edge("collect", "analyse")
    graph.add_edge("analyse", "check")
    graph.add_conditional_edges("check", work.after_check, ["again", "advise"])
    graph.add_edge("advise", "publish")
    graph.add_conditional_edges("publish", work.after_publish, ["decide", END])
    graph.add_edge("decide", "act")
    graph.add_edge("act", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)


async def _nothing(_: State) -> State:
    return {}


async def advance(graph: Any, thread_id: UUID, may_continue: bool) -> State | None:
    """Start the graph, or continue after the last saved step. None means it waits for a person.

    `may_continue` says that a decision was made or that the time for it has passed.
    """
    config = {
        "configurable": {"thread_id": str(thread_id)},
        "max_concurrency": 2,
        "recursion_limit": 25,  # a last safeguard; the rounds are limited in `check`
    }
    saved = await graph.aget_state(config)
    start: Any = None
    if not saved.values:
        start = {"round": 1, "warnings": [], "branches": {}, "tasks": {}}
    elif saved.interrupts:
        if not may_continue:
            return None
        start = Command(resume=True)
    async with asyncio.timeout(ACTIVE_SECONDS + MODEL_SECONDS):
        final: State = await graph.ainvoke(start, config)
    return None if "__interrupt__" in final else final
