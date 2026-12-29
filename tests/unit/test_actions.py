"""Which change may be proposed, and how its result is judged. No AI is involved in either."""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from opsmind.adapters.simulated_change import after_change
from opsmind.domain import evidence as e
from opsmind.domain.actions import ProposalBody, judge, propose
from opsmind.domain.investigation import Confidence, Diagnosis, Hypothesis, Measured
from opsmind.markdown import plain

AT = datetime(2026, 1, 1, tzinfo=UTC)
CAUSE = Hypothesis(
    label="H1", title="t", mechanism="m", change_id="chg-1", claims=[], missing=[],
    confidence=Confidence.SUPPORTED, reasons=[],
)  # fmt: skip


def diff(
    before: str | None = "50", after: str | None = "10", key: str = "db.pool.max_connections",
    service: str = "api", kind: str = "config",
) -> e.ToolResult:  # fmt: skip
    change = e.Change(
        id="chg-1", service=service, change_type=kind, revision="r", started_at=AT, finished_at=AT,
        summary="s",
    )  # fmt: skip
    entry = e.DiffEntry(key=key, before=before, after=after)
    return e.ToolResult(status=e.ResultStatus.OK, data=e.ChangeDiff(change=change, entries=[entry]))


def proposed(
    result: e.ToolResult, diagnosis: Diagnosis = Diagnosis.PROBABLE_CAUSE
) -> ProposalBody | None:
    return propose(diagnosis, [CAUSE], [result], "api")


def test_only_an_allowed_setting_goes_back_to_its_earlier_value() -> None:
    body = proposed(diff())
    assert body is not None
    assert (body.current_value, body.new_value) == ("10", "50")
    assert body.digest != body.model_copy(update={"new_value": "51"}).digest


@pytest.mark.parametrize(
    "result",
    [
        diff(key="auth.enabled"), diff(before="500"), diff(before="0"), diff(before="50; drop"),
        diff(before=None), diff(service="other"), diff(kind="deployment"),
    ],
)  # fmt: skip
def test_everything_else_is_left_to_people(result: e.ToolResult) -> None:
    assert proposed(result) is None


def test_an_uncertain_cause_proposes_nothing() -> None:
    assert proposed(diff(), Diagnosis.INCONCLUSIVE) is None


BEFORE = {"error_rate": 0.1, "db_pool_wait_p95": 5.0}
DURING = {"error_rate": 12.0, "db_pool_wait_p95": 900.0}


@pytest.mark.parametrize(
    ("during", "limit", "expected"),
    [
        (DURING, 50, "observed_improvement"),
        (DURING, 20, "no_improvement"),  # still too few connections
        ({"error_rate": 12.0, "db_pool_wait_p95": 6.0}, 50, "no_improvement"),  # not the pool
    ],
)
def test_the_change_helps_only_if_it_was_the_problem(
    during: dict[str, float], limit: int, expected: str
) -> None:
    after = after_change(BEFORE, during, needed=30, limit=limit, seed=UUID(int=1))
    measured = [
        Measured(metric=m, unit="", before=BEFORE[m], during=during[m], after=after[m])
        for m in BEFORE
    ]
    assert judge(measured) == expected


def test_without_a_measurement_recovery_is_unknown() -> None:
    assert judge([]) == "unknown"


def test_markdown_from_people_and_models_is_inert() -> None:
    text = plain("<b>x</b> [a](https://evil.test)\n# title")
    assert "<b>" not in text
    assert "https://" not in text
    assert "\n" not in text
    assert "\\[a\\]" in text
