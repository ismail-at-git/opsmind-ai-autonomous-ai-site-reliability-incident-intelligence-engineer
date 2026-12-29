"""What the AI may return, and what a finished investigation contains.

Every class whose name ends in `Answer` is written by a model, so nothing in it is trusted until
`opsmind.workflows.verify` has checked it.
"""

from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from opsmind.domain.evidence import Metric

Relation = Literal["supports", "contradicts"]
Tool = Literal[
    "summarize_logs",
    "search_logs",
    "compare_windows",
    "get_metric_series",
    "list_changes",
    "search_docs",
]


class Check(BaseModel):
    """One question for one tool. Code turns it into a real request, or refuses it."""

    question: str = Field(max_length=300)
    tool: Tool
    service: str | None = Field(default=None, description="One of the listed services.")
    metric: Metric | None = Field(default=None, description="Only for the two metric tools.")
    error_code: str | None = Field(default=None, description="Only for search_logs.")
    search_words: str | None = Field(
        default=None, max_length=300, description="Only for search_docs."
    )


class PlanAnswer(BaseModel):
    summary: str = Field(max_length=400, description="What will be compared, in one sentence.")
    checks: list[Check] = Field(max_length=8)


class ClaimAnswer(BaseModel):
    statement: str = Field(max_length=400)
    evidence: str = Field(max_length=8, description="One evidence label such as E3.")
    quote: str = Field(
        max_length=300, description="Characters copied exactly from that evidence, one line."
    )
    relation: Relation


class HypothesisAnswer(BaseModel):
    title: str = Field(max_length=160)
    mechanism: str = Field(max_length=800, description="How this cause leads to the symptoms.")
    change_id: str | None = Field(
        default=None, max_length=40, description="The change that started it, if there is one."
    )
    claims: list[ClaimAnswer] = Field(max_length=8)
    missing: list[str] = Field(max_length=5, description="What would confirm or exclude it.")


class AnalysisAnswer(BaseModel):
    summary: str = Field(max_length=800)
    impact: list[ClaimAnswer] = Field(max_length=4, description="What users noticed, measured.")
    hypotheses: list[HypothesisAnswer] = Field(max_length=4, description="Most likely first.")
    conclusion: Literal["probable_cause", "inconclusive"]
    follow_up: list[Check] = Field(
        max_length=3, description="Only checks that could change the conclusion."
    )


class ClaimReview(BaseModel):
    claim: str = Field(max_length=8, description="A claim label such as H1C2.")
    verdict: Literal["supported", "partly", "not_supported"]
    reason: str = Field(max_length=300)


class HypothesisReview(BaseModel):
    hypothesis: str = Field(max_length=4, description="A label such as H1.")
    mechanism_fits: bool
    alternative_still_possible: bool = Field(
        description="True if another cause explains the same evidence equally well."
    )
    decisive_contradiction: str | None = Field(default=None, max_length=300)
    reason: str = Field(max_length=400)


class ReviewAnswer(BaseModel):
    claims: list[ClaimReview] = Field(max_length=40)
    hypotheses: list[HypothesisReview] = Field(max_length=4)


class RecommendationAnswer(BaseModel):
    action: str = Field(max_length=300)
    reason: str = Field(max_length=400)
    evidence: list[str] = Field(max_length=5, description="Evidence labels such as E3.")
    preconditions: list[str] = Field(max_length=5)
    risk: str = Field(max_length=300)
    rollback: str = Field(max_length=300)
    verification: str = Field(max_length=300)


class AdviceAnswer(BaseModel):
    recommendations: list[RecommendationAnswer] = Field(max_length=4)


class SingleAnswer(BaseModel):
    """Everything in one call, for comparison with the separate roles."""

    analysis: AnalysisAnswer
    review: ReviewAnswer
    advice: AdviceAnswer


class Confidence(StrEnum):
    """A rubric applied by code. It is not a probability and the model does not choose it."""

    INSUFFICIENT = "insufficient"
    TENTATIVE = "tentative"
    SUPPORTED = "supported_probable"


class Diagnosis(StrEnum):
    PROBABLE_CAUSE = "probable_cause"
    INCONCLUSIVE = "inconclusive"


class Claim(BaseModel):
    label: str
    statement: str
    evidence: str
    quote: str
    relation: Relation
    problems: list[str] = Field(description="Why the claim is not used. Empty if it holds.")
    review: str | None = Field(description="The reviewer's verdict. An opinion, not a check.")
    review_reason: str | None = None

    @property
    def holds(self) -> bool:
        return not self.problems


class Hypothesis(BaseModel):
    label: str
    title: str
    mechanism: str
    change_id: str | None
    claims: list[Claim]
    missing: list[str]
    confidence: Confidence
    reasons: list[str] = Field(description="Which requirements for more confidence are not met.")


class Recommendation(RecommendationAnswer):
    pass


class EvidenceNote(BaseModel):
    label: str
    note: str


class ModelUsage(BaseModel):
    calls: int
    unknown_calls: int = Field(description="Calls whose tokens the provider did not report.")
    input_tokens: int
    output_tokens: int
    models: list[str]


Decided = Literal["approved", "rejected"]
Recovery = Literal["not_attempted", "observed_improvement", "no_improvement", "unknown"]


class Measured(BaseModel):
    """One metric before the incident, during it, and after the simulated change."""

    metric: str
    unit: str
    before: float
    during: float
    after: float | None


class ActionResult(BaseModel):
    """The proposed simulated change and what became of it."""

    proposal_id: UUID
    digest: str
    service: str
    setting: str
    current_value: str
    new_value: str
    decision: Decided | None
    decided_at: datetime | None
    outcome: Literal["applied", "not_applied"] | None
    reason: str | None
    measured: list[Measured] | None


class TimelineEntry(BaseModel):
    at: datetime
    event: str
    evidence: str | None


class Report(BaseModel):
    schema_version: Literal["1"] = "1"
    # Preliminary while a proposal waits for a decision. The final report is a new version.
    stage: Literal["preliminary", "final"] = "preliminary"
    synthetic: bool = True
    service: str
    window_start: datetime
    window_end: datetime
    reported: str
    profile: str
    diagnosis: Diagnosis
    confidence: Confidence
    summary: str
    impact: list[Claim]
    hypotheses: list[Hypothesis]
    gaps: list[EvidenceNote]
    recommendations: list[Recommendation]
    warnings: list[str]
    rounds: int
    usage: ModelUsage
    limitations: list[str]
    timeline: list[TimelineEntry] = []
    action: ActionResult | None = None
    recovery: Recovery = "not_attempted"
