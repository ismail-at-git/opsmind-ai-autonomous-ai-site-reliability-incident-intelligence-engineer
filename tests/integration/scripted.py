"""Scripted answers instead of an AI. They exist only in the tests; the application cannot use them.

They quote whatever evidence they are given, so the checks behind them are the real ones.
"""

import html
import re
from collections.abc import Callable

from pydantic import BaseModel

from opsmind.domain.investigation import (
    AdviceAnswer,
    AnalysisAnswer,
    Check,
    ClaimAnswer,
    HypothesisAnswer,
    HypothesisReview,
    PlanAnswer,
    RecommendationAnswer,
    ReviewAnswer,
    SingleAnswer,
)
from opsmind.models import gateway as g

Script = Callable[[str], BaseModel]


class ScriptedProvider:
    name = "test-only"
    model = "script"

    def __init__(self, **answers: Script | Exception) -> None:
        self.answers = answers
        self.asked: list[str] = []
        self.seen: list[str] = []

    async def ask(
        self, system: str, user: str, schema: type[BaseModel], max_tokens: int, timeout: float
    ) -> g.RawAnswer:
        name = schema.__name__.removesuffix("Answer").lower()
        self.asked.append(name)
        self.seen.append(user)
        answer = self.answers.get(name, DEFAULTS[name])
        if isinstance(answer, Exception):
            raise answer
        return g.RawAnswer(
            answer(html.unescape(user)).model_dump_json(), "script-1", g.Usage(100, 50)
        )


def quote(prompt: str, pattern: str) -> tuple[str, str]:
    """Find a line of evidence and the label it belongs to, as a careful model would."""
    label = ""
    for line in prompt.splitlines():
        if found := re.match(r"(E\d+) \[", line):
            label = found[1]
        if re.search(pattern, line):
            return label, line
    raise AssertionError(f"no evidence matches {pattern}")


def claim(prompt: str, pattern: str) -> ClaimAnswer:
    label, line = quote(prompt, pattern)
    return ClaimAnswer(statement="It rose.", evidence=label, quote=line, relation="supports")


def plan(_: str) -> PlanAnswer:
    return PlanAnswer(
        summary="Compare revisions.",
        checks=[
            Check(question="Did requests wait?", tool="compare_windows", metric="db_pool_wait_p95"),
            Check(question="Is it another tenant?", tool="summarize_logs", service="orders-api"),
        ],
    )


def analyse(prompt: str) -> AnalysisAnswer:
    return AnalysisAnswer(
        summary="Too few connections.",
        impact=[claim(prompt, "error_rate during")],
        hypotheses=[
            HypothesisAnswer(
                title="Smaller pool", mechanism="Requests wait.", change_id="chg-104", missing=[],
                claims=[claim(prompt, "DB_POOL_TIMEOUT: "), claim(prompt, "pool_wait_p95 during")],
            )
        ],
        conclusion="probable_cause",
        follow_up=[],
    )  # fmt: skip


def unsure(prompt: str) -> AnalysisAnswer:
    """Never satisfied: always wants one more check that has not been made."""
    metrics = ("cpu_utilization", "db_pool_in_use", "db_pool_wait_p95")
    return analyse(prompt).model_copy(
        update={
            "conclusion": "inconclusive",
            "follow_up": [Check(question="q", tool="get_metric_series", metric=m) for m in metrics],
        }
    )


def review(_: str) -> ReviewAnswer:
    opinion = HypothesisReview(
        hypothesis="H1", mechanism_fits=True, alternative_still_possible=False, reason="Fits."
    )
    return ReviewAnswer(claims=[], hypotheses=[opinion])


def advise(prompt: str) -> AdviceAnswer:
    def recommend(label: str) -> RecommendationAnswer:
        return RecommendationAnswer(
            action="Restore the setting.", reason="r", evidence=[label], preconditions=[],
            risk="low", rollback="Put it back.", verification="Watch the errors.",
        )  # fmt: skip

    return AdviceAnswer(recommendations=[recommend("E1"), recommend("E99")])


def single(prompt: str) -> SingleAnswer:
    return SingleAnswer(analysis=analyse(prompt), review=review(prompt), advice=advise(prompt))


DEFAULTS: dict[str, Script] = {
    "plan": plan, "analysis": analyse, "review": review, "advice": advise, "single": single,
}  # fmt: skip
