"""Rules that decide what the AI may ask and what it may claim. No model is involved."""

from datetime import datetime
from typing import Any
from uuid import UUID

import pytest

from opsmind.domain import evidence as e
from opsmind.domain.investigation import (
    AnalysisAnswer,
    Check,
    ClaimAnswer,
    ClaimReview,
    Confidence,
    Diagnosis,
    HypothesisAnswer,
    HypothesisReview,
    ReviewAnswer,
)
from opsmind.workflows import policy, verify
from opsmind.workflows.render import Item, redact, table


def at(clock: str) -> datetime:
    return datetime.fromisoformat(f"2026-03-10T{clock}Z")


WINDOW = e.Window(start=at("14:00:00"), end=at("15:00:00"))
SCOPE = policy.Scope("checkout-api", ["checkout-api", "payments-api"], WINDOW)


def item(number: int, tool: str, request: e.Request, data: e.Data) -> Item:
    return Item(
        id=UUID(int=number),
        number=number,
        tool=tool,
        evidence_class=e.evidence_class(tool),
        request=e.normalized(request),
        result=e.ToolResult(status=e.ResultStatus.OK, data=data),
    )


def change(started: str) -> Item:
    data = e.Change(
        id="chg-1", service="checkout-api", change_type="config", revision="cfg-9",
        started_at=at(started), finished_at=at("14:30:00"), summary="Update settings",
    )  # fmt: skip
    return item(3, "list_changes", e.ListChanges(window=WINDOW), e.Changes(changes=[data]))


def evidence(change_started: str = "13:57:00") -> list[Item]:
    group = e.LogGroup(
        level="ERROR", error_code="DB_POOL_TIMEOUT", revision="cfg-9", count=352,
        first_at=at("14:01:03"), last_at=at("14:59:00"), example_id="log-00001",
    )  # fmt: skip
    before = e.WindowStatistics(samples=60, minimum=0.1, maximum=0.5, median=0.3, mean=0.3)
    during = e.WindowStatistics(samples=60, minimum=9, maximum=20, median=17.31, mean=17)
    comparison = e.CompareWindows(
        service="checkout-api", metric="error_rate", baseline=SCOPE.baseline, incident=WINDOW
    )
    passage = e.Passage(
        id=UUID(int=9), document="pool", version=1, document_fingerprint="f", title="Pool",
        service=None, heading="Pool", start_line=1, end_line=1, text="The pool is too small.",
    )  # fmt: skip
    return [
        item(1, "summarize_logs", e.SummarizeLogs(service="checkout-api", window=WINDOW),
             e.LogSummary(total=476, groups=[group], late_records=0)),
        item(2, "compare_windows", comparison,
             e.Comparison(metric="error_rate", unit="percent", baseline=before, incident=during,
                          median_ratio=57.7)),
        change(change_started),
        item(4, "search_docs", e.SearchDocs(query="pool"),
             e.Passages(path="hybrid", index="i", embedding_model=None, reranking_model=None,
                        passages=[passage], candidates=[])),
    ]  # fmt: skip


def claim(statement: str, label: str, quote: str, relation: Any = "supports") -> ClaimAnswer:
    return ClaimAnswer(statement=statement, evidence=label, quote=quote, relation=relation)


LOGS = claim("352 errors come from cfg-9.", "E1", "ERROR DB_POOL_TIMEOUT: 352 records")
RATE = claim("The error rate rose to 17.3 percent.", "E2", "error_rate during the incident")


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        (LOGS, None),
        (RATE, None),  # 17.31 may be rounded
        (claim("Errors.", "E9", "ERROR"), "does not exist"),
        (claim("Errors.", "E1", "ERROR DB_POOL_TIMEOUT: 999 records"), "quote is not in"),
        (claim("Errors.", "E1", "a"), "quote is not in"),
        (
            claim("The rate rose to 18 percent.", "E2", "error_rate during"),
            "Not in that evidence: 18",
        ),
        (claim("The pool is small.", "E4", "The pool is too small"), "runbook cannot show"),
    ],
)
def test_claims_are_checked_against_the_evidence(answer: ClaimAnswer, problem: str | None) -> None:
    problems = verify.check_claim(answer, {i.label: i for i in evidence()})

    assert bool(problems) is (problem is not None)
    assert problem is None or problem in " ".join(problems)


def test_names_and_times_are_not_treated_as_quantities() -> None:
    text = "Since 14:01:03 cfg-9 returned HTTP2 errors in chg-1, v5.4.0 and api/v1."
    assert verify._values(text) == []
    assert verify._values("352 errors, 1,884.5 ms.") == [(352, 0), (1884.5, 1)]


def analysis(*claims: ClaimAnswer, change_id: str | None = "chg-1") -> AnalysisAnswer:
    return AnalysisAnswer(
        summary="s", impact=[], follow_up=[], conclusion="probable_cause",
        hypotheses=[HypothesisAnswer(title="Pool", mechanism="m", change_id=change_id,
                                     claims=list(claims), missing=[])],
    )  # fmt: skip


def review(**changes: Any) -> ReviewAnswer:
    values = {"mechanism_fits": True, "alternative_still_possible": False, **changes}
    return ReviewAnswer(
        claims=[], hypotheses=[HypothesisReview(hypothesis="H1", reason="r", **values)]
    )


def judge(
    answer: AnalysisAnswer, opinion: ReviewAnswer, items: list[Item] | None = None
) -> tuple[Diagnosis, Confidence]:
    _, hypotheses = verify.assess(answer, opinion, items or evidence(), "checkout-api")
    return verify.conclude(answer, hypotheses)


def test_a_probable_cause_needs_every_requirement() -> None:
    good = analysis(LOGS, RATE)
    supported = (Diagnosis.PROBABLE_CAUSE, Confidence.SUPPORTED)
    tentative = (Diagnosis.INCONCLUSIVE, Confidence.TENTATIVE)
    insufficient = (Diagnosis.INCONCLUSIVE, Confidence.INSUFFICIENT)

    assert judge(good, review()) == supported
    assert judge(good, verify.NOT_REVIEWED) == tentative
    assert judge(good, review(alternative_still_possible=True)) == tentative
    assert judge(good, review(mechanism_fits=False)) == tentative
    assert judge(good, review(decisive_contradiction="E2 rules it out")) == insufficient
    assert judge(analysis(LOGS, LOGS), review()) == tentative  # one source, quoted twice
    assert judge(analysis(LOGS, RATE, change_id="chg-7"), review()) == insufficient
    # The change began after the first error, so it cannot have caused it.
    assert judge(good, review(), evidence("14:10:00")) == insufficient
    unsure = good.model_copy(update={"conclusion": "inconclusive"})
    assert judge(unsure, review()) == tentative


def test_a_rejected_claim_gives_no_support() -> None:
    opinion = review()
    opinion.claims = [ClaimReview(claim="H1C2", verdict="not_supported", reason="Says less.")]

    assert judge(analysis(LOGS, RATE), opinion)[1] is Confidence.TENTATIVE
    assert judge(analysis(claim("x", "E9", "none")), review())[1] is Confidence.INSUFFICIENT


def test_proposed_checks_stay_inside_the_incident() -> None:
    basic = policy.basic_checks(SCOPE)
    proposed = [
        Check(question="q", tool="compare_windows", metric="cpu_utilization"),
        Check(question="q", tool="compare_windows", metric="cpu_utilization"),
        Check(question="q", tool="compare_windows", metric="error_rate"),  # is a basic check
        Check(question="q", tool="summarize_logs", service="orders-api"),
        Check(question="q", tool="compare_windows"),
        Check(question="q", tool="search_logs", error_code="x'; DROP TABLE"),
        Check(question="q", tool="list_changes"),
        Check(question="q", tool="summarize_logs", service="payments-api"),  # basic as well
        Check(question="q", tool="get_metric_series", metric="error_rate"),
        Check(question="q", tool="search_docs", search_words="pool"),
    ]
    decision = policy.decide(proposed, SCOPE, [task.key for task in basic], room=2)

    assert [task.tool for task in decision.allowed] == ["compare_windows", "get_metric_series"]
    assert len(decision.refused) == 4
    assert "outside this incident" in decision.refused[0]
    assert "no tool calls are left" in decision.refused[-1]


def summary(number: int, window: e.Window, *groups: tuple[str, str | None, str]) -> Item:
    found = [
        e.LogGroup(level=level, error_code=code, revision="cfg-9", count=9, first_at=at(first),
                   last_at=at("14:59:00"), example_id="log-00001")
        for level, code, first in groups
    ]  # fmt: skip
    data = e.LogSummary(total=99, groups=found, late_records=0)
    request = e.SummarizeLogs(service="checkout-api", window=window)
    return item(number, "summarize_logs", request, data)


def test_messages_of_new_codes_are_read_first() -> None:
    before = summary(1, SCOPE.baseline, ("ERROR", "OLD_ERROR", "13:00:00"))
    during = summary(
        2, WINDOW, ("INFO", None, "14:00:00"), ("ERROR", "OLD_ERROR", "14:00:00"),
        ("INFO", "NEW_EVENT", "14:00:00"), ("ERROR", "NEW_ERROR", "14:02:00"),
        ("WARN", "NEW_WARNING", "14:02:00"),
    )  # fmt: skip
    routine = verify.routine_codes([before, during], "checkout-api")
    assert routine == {"OLD_ERROR"}
    assert isinstance(during.result.data, e.LogSummary)
    read = policy.messages_to_read(during.result.data, routine, SCOPE, "checkout-api")

    assert [request.error_code for request in read] == ["NEW_ERROR", "NEW_EVENT", "NEW_WARNING"]


def test_routine_errors_do_not_clear_a_change() -> None:
    """An error that is always there says nothing about when the incident began."""
    before = summary(1, SCOPE.baseline, ("ERROR", "OLD_ERROR", "13:00:00"))
    during = summary(
        2, WINDOW, ("ERROR", "OLD_ERROR", "14:00:00"), ("ERROR", "NEW_ERROR", "14:20:00")
    )
    assert verify._first_error([before, during], "checkout-api") == at("14:20:00")


def test_only_a_missing_second_source_asks_for_another_round() -> None:
    sure = analysis(LOGS)
    _, hypotheses = verify.assess(sure, review(), evidence(), "checkout-api")
    assert hypotheses[0].reasons == [verify.ONE_SOURCE]
    assert verify.needs_a_source(sure, hypotheses)
    assert not verify.needs_a_source(
        sure.model_copy(update={"conclusion": "inconclusive"}), hypotheses
    )
    open_question = review()
    open_question.hypotheses[0].alternative_still_possible = True
    _, hypotheses = verify.assess(sure, open_question, evidence(), "checkout-api")
    assert not verify.needs_a_source(sure, hypotheses)


def test_partly_supported_claims_and_wrong_units_do_not_count_fully() -> None:
    opinion = review()
    opinion.claims = [ClaimReview(claim="H1C2", verdict="partly", reason="Says less.")]
    assert judge(analysis(LOGS, RATE), review())[1] is Confidence.SUPPORTED
    assert judge(analysis(LOGS, RATE), opinion)[1] is Confidence.TENTATIVE

    items = {i.label: i for i in evidence()}
    right = RATE.model_copy(update={"statement": "The error rate was 17.31 percent."})
    wrong = RATE.model_copy(update={"statement": "Requests took 17.31 seconds."})
    assert verify.check_claim(right, items) == []
    assert verify.check_claim(wrong, items) == ["Its unit is not in that evidence."]


def test_no_sure_cause_when_the_start_was_not_recorded() -> None:
    gap = e.Gap(start=at("13:50:00"), end=at("14:30:00"), reason="agent restarted")
    items = evidence()
    blind = [
        i.model_copy(update={"result": i.result.model_copy(update={"gaps": [gap]})}) for i in items
    ]
    assert judge(analysis(LOGS, RATE), review(), blind) == (
        Diagnosis.INCONCLUSIVE, Confidence.TENTATIVE,
    )  # fmt: skip
    # The error rate still shows the start, so the logs alone may be missing.
    assert judge(analysis(LOGS, RATE), review(), [blind[0], *items[1:]])[1] is Confidence.SUPPORTED


def test_message_reads_are_shared_between_dependencies() -> None:
    names = ["checkout-api", "a", "b", "c"]
    scope = policy.Scope("checkout-api", names, WINDOW)
    codes = [("ERROR", f"CODE_{n}", "14:01:00") for n in range(5)]
    data = summary(1, WINDOW, *codes).result.data
    assert isinstance(data, e.LogSummary)
    read = [len(policy.messages_to_read(data, [], scope, name)) for name in names]
    assert read == [3, 1, 1, 1]


def test_missing_telemetry_is_written_as_unknown() -> None:
    gap = e.Gap(start=at("14:00:00"), end=at("14:30:00"), reason="agent restarted")
    missing = evidence()[0].model_copy(
        update={"result": e.ToolResult(status=e.ResultStatus.UNAVAILABLE, gaps=[gap])}
    )

    assert "Not recorded. Nothing is known." in table([missing])
    assert "Not recorded from 14:00:00 to 14:30:00 UTC" in table([missing])


def test_secrets_are_removed_before_a_model_sees_them() -> None:
    text = "mail ana@example.test password=hunter2 Bearer abcdefgh12345 AIzaSyA1234567890abc ok"
    cleaned = redact(text)

    for secret in ("ana@", "hunter2", "abcdefgh12345", "AIzaSyA"):
        assert secret not in cleaned
    assert cleaned.endswith("ok")
