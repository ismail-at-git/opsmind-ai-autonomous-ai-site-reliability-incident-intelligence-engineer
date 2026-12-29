"""Decides which checks may run. The model proposes; this code allows, narrows or refuses."""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Literal

from pydantic import BaseModel, ValidationError

from opsmind.domain import evidence as e
from opsmind.domain.investigation import Check

Branch = Literal["logs", "metrics", "changes", "research"]
BRANCH: dict[str, Branch] = {
    "summarize_logs": "logs",
    "search_logs": "logs",
    "compare_windows": "metrics",
    "get_metric_series": "metrics",
    "list_changes": "changes",
    "get_change_diff": "changes",
    "search_docs": "research",
    "search_reviewed_incidents": "research",
}
MAX_DOC_SEARCHES = 2
MAX_DEPENDENCIES = 3
MAX_MESSAGE_CODES = 3  # for the reported service, and as many for all the others together


def baseline_of(window: e.Window) -> e.Window:
    """As long as the incident, ending 15 minutes before it to leave out the onset."""
    end = window.start - timedelta(minutes=15)
    return e.Window(start=end - (window.end - window.start), end=end)


class Task(BaseModel):
    """An allowed call. `request` has been validated for its tool."""

    question: str
    tool: str
    request: dict[str, object]

    @property
    def key(self) -> str:
        return f"{self.tool}:{sorted(self.request.items(), key=lambda pair: pair[0])}"


@dataclass(frozen=True)
class Scope:
    service: str
    services: list[str]
    window: e.Window
    # The reported words, to look for similar reviewed incidents. None leaves that out.
    remember: str | None = None

    @property
    def baseline(self) -> e.Window:
        return baseline_of(self.window)

    @property
    def around(self) -> e.Window:
        return e.Window(start=self.baseline.start, end=self.window.end)


@dataclass
class Decision:
    allowed: list[Task] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)


def _task(question: str, tool: str, request: e.Request) -> Task:
    return Task(question=question, tool=tool, request=e.normalized(request))


def basic_checks(scope: Scope) -> list[Task]:
    """Always run, so that a poor plan cannot leave out the essentials."""
    checks = [
        # First, so that codes which are always there can be told from new ones.
        _task(
            "What is normally logged?",
            "summarize_logs",
            e.SummarizeLogs(service=scope.service, window=scope.baseline),
        )
    ]
    others = [name for name in scope.services if name != scope.service]
    checks += [
        _task(
            f"What did {service} log, and by which revision?",
            "summarize_logs",
            e.SummarizeLogs(service=service, window=scope.window),
        )
        for service in [scope.service, *others[:MAX_DEPENDENCIES]]
    ]
    metrics: tuple[e.Metric, ...] = ("error_rate", "latency_p95", "request_rate")
    checks += [
        _task(
            f"How did {metric} change?",
            "compare_windows",
            e.CompareWindows(
                service=scope.service,
                metric=metric,
                baseline=scope.baseline,
                incident=scope.window,
            ),
        )
        for metric in metrics
    ]
    checks.append(_task("What was changed?", "list_changes", e.ListChanges(window=scope.around)))
    if scope.remember:
        checks.append(
            _task(
                "Have people reviewed something similar before?",
                "search_reviewed_incidents",
                e.SearchReviewedIncidents(query=scope.remember[:400]),
            )
        )
    return checks


def messages_to_read(
    summary: e.LogSummary, routine: Iterable[str], scope: Scope, service: str
) -> list[e.SearchLogs]:
    """A code only names a problem. Its messages often say what happened, so some are always read.

    New codes come first, then errors. Nobody has to guess a code before it has been seen.
    """
    known = set(routine)
    others = min(len(scope.services) - 1, MAX_DEPENDENCIES)
    room = MAX_MESSAGE_CODES if service == scope.service else MAX_MESSAGE_CODES // others
    errors: dict[str, bool] = {}
    for group in summary.groups:
        if group.error_code:
            errors[group.error_code] = errors.get(group.error_code, False) or group.level == "ERROR"
    ranked = sorted(errors, key=lambda code: (code in known, not errors[code]))
    return [
        e.SearchLogs(service=service, window=scope.window, error_code=code, limit=3)
        for code in ranked[:room]
    ]


def fixed_checks(scope: Scope, words: str) -> list[Task]:
    """The whole collection when no model makes a plan."""
    metrics: tuple[e.Metric, ...] = ("cpu_utilization", "db_pool_wait_p95")
    wanted = [
        Check(question=f"How did {m} change?", tool="compare_windows", metric=m) for m in metrics
    ]
    for service in scope.services:
        if service != scope.service:
            wanted += [
                Check(question="What did it log?", tool="summarize_logs", service=service),
                Check(
                    question="Was it slow?",
                    tool="compare_windows",
                    service=service,
                    metric="latency_p95",
                ),
            ]
    wanted.append(
        Check(question="What do the runbooks say?", tool="search_docs", search_words=words[:300])
    )
    basic = basic_checks(scope)
    return basic + decide(wanted, scope, {task.key for task in basic}, 12).allowed


def decide(checks: Sequence[Check], scope: Scope, known: Iterable[str], room: int) -> Decision:
    """Turn proposals into requests. `room` is how many more tool calls the run may make."""
    decision = Decision()
    seen = set(known)
    searches = 0
    for check in checks:
        service = check.service or scope.service
        if service not in scope.services:
            decision.refused.append(f"{check.tool}: {service[:40]!r} is outside this incident.")
            continue
        try:
            task = _task(check.question, check.tool, _request(check, service, scope))
        except (ValidationError, ValueError):
            decision.refused.append(f"{check.tool}: the request was not valid.")
            continue
        if check.tool == "search_docs":
            searches += 1
            if searches > MAX_DOC_SEARCHES:
                decision.refused.append("search_docs: too many searches.")
                continue
        if task.key in seen:
            continue  # already asked, so its answer is known
        if len(decision.allowed) >= room:
            decision.refused.append(f"{check.tool}: no tool calls are left.")
            continue
        seen.add(task.key)
        decision.allowed.append(task)
    return decision


def _request(check: Check, service: str, scope: Scope) -> e.Request:
    match check.tool:
        case "summarize_logs":
            return e.SummarizeLogs(service=service, window=scope.window)
        case "search_logs":
            code = check.error_code.strip().upper() if check.error_code else None
            return e.SearchLogs(
                service=service,
                window=scope.window,
                error_code=code or None,
                level=None if code else "ERROR",
                limit=8,
            )
        case "list_changes":
            return e.ListChanges(window=scope.around)
        case "search_docs":
            words = re.sub(r"\s+", " ", check.search_words or check.question).strip()
            return e.SearchDocs(query=words[:400], limit=3)
    if check.metric is None:
        raise ValueError("a metric is needed")
    if check.tool == "get_metric_series":
        return e.GetMetricSeries(service=service, metric=check.metric, window=scope.around)
    return e.CompareWindows(
        service=service, metric=check.metric, baseline=scope.baseline, incident=scope.window
    )
