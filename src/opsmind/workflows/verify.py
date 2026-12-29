"""Checks what the model wrote against the stored evidence, and applies the confidence rubric.

These checks are objective: a quote is in the evidence or it is not. The reviewer model's opinion
is kept apart. It can lower the confidence, but it can never repair a failed check.
"""

import re
from collections.abc import Sequence
from datetime import datetime

from opsmind.domain import evidence as e
from opsmind.domain.investigation import (
    AnalysisAnswer,
    Claim,
    ClaimAnswer,
    Confidence,
    Diagnosis,
    Hypothesis,
    HypothesisReview,
    ReviewAnswer,
)
from opsmind.workflows.render import Item, heading, lines

# Numbers on their own, not parts of names such as cfg-58, HTTP2 or 14:01:03.
NUMBER = re.compile(r"(?<![\w.:/-])\d+(?:[.,]\d+)*(?![\w:/-]|\.\w)")
WHITESPACE = re.compile(r"\s+")


ONE_SOURCE = "All its support comes from one source."


def _plain(text: str) -> str:
    return WHITESPACE.sub(" ", text).strip().strip("\"'`“”").rstrip(".").lower()


# A number followed by a unit, and how the same unit may be written in the evidence.
UNITS = (
    (re.compile(r"\d\s*(?:%|percent\b)", re.I), re.compile(r"%|percent", re.I)),
    (re.compile(r"\d\s*(?:ms|milliseconds?)\b", re.I), re.compile(r"ms\b|millisecond", re.I)),
    (re.compile(r"\d\s*(?:s|seconds?)\b", re.I), re.compile(r"\bs\b|second", re.I)),
)


def _values(text: str) -> list[tuple[float, int]]:
    found = []
    for match in NUMBER.findall(text):
        number = match.replace(",", "")
        if number.count(".") > 1:
            continue  # a version, not a quantity
        found.append((float(number), len(number.partition(".")[2])))
    return found


def _number_is_known(value: float, decimals: int, known: Sequence[float]) -> bool:
    """A number may be rounded, but not invented."""
    return any(abs(value - other) <= 0.5 * 10**-decimals + 1e-9 for other in known)


def check_claim(claim: ClaimAnswer, items: dict[str, Item]) -> list[str]:
    item = items.get(claim.evidence)
    if item is None:
        return ["The evidence it names does not exist."]
    problems = []
    quote = _plain(claim.quote)
    if len(quote) < 4 or not any(quote in _plain(line) for line in lines(item)):
        problems.append("The quote is not in that evidence.")
    text = "\n".join([heading(item), *lines(item)])
    known = [value for value, _ in _values(text)]
    unknown = [
        f"{value:g}"
        for value, decimals in _values(claim.statement)
        if not _number_is_known(value, decimals, known)
    ]
    if unknown:
        problems.append(f"Not in that evidence: {', '.join(unknown[:3])}.")
    elif any(said.search(claim.statement) and not meant.search(text) for said, meant in UNITS):
        problems.append("Its unit is not in that evidence.")
    if item.evidence_class is e.EvidenceClass.GUIDANCE:
        problems.append("A runbook cannot show what happened.")
    if item.evidence_class is e.EvidenceClass.HISTORICAL:
        problems.append("An earlier incident cannot show what happened in this one.")
    return problems


def _summaries(items: Sequence[Item], service: str) -> list[tuple[datetime, e.LogSummary]]:
    """The log summaries of a service with the start of their window, earliest first."""
    found = [
        (datetime.fromisoformat(item.request["window"]["start"]), item.result.data)
        for item in items
        if item.request.get("service") == service and isinstance(item.result.data, e.LogSummary)
    ]
    return sorted(found, key=lambda pair: pair[0])


def routine_codes(items: Sequence[Item], service: str) -> set[str]:
    """Codes that were already logged before the incident."""
    summaries = _summaries(items, service)
    return {
        group.error_code
        for start, summary in summaries
        if start < summaries[-1][0]
        for group in summary.groups
        if group.error_code
    }


def _first_error(items: Sequence[Item], service: str) -> datetime | None:
    """The first error of a kind that is new. Services often log a few errors at any time."""
    routine = routine_codes(items, service)
    summaries = _summaries(items, service)
    times = [
        group.first_at
        for start, summary in summaries
        if start == summaries[-1][0]
        for group in summary.groups
        if group.level == "ERROR" and group.error_code not in routine
    ]
    return min(times, default=None)


def _changes(items: Sequence[Item]) -> dict[str, e.Change]:
    found = {}
    for item in items:
        if isinstance(item.result.data, e.Changes):
            found.update({change.id: change for change in item.result.data.changes})
    return found


def _claims(
    answers: Sequence[ClaimAnswer], prefix: str, items: dict[str, Item], review: ReviewAnswer
) -> list[Claim]:
    opinions = {opinion.claim: opinion for opinion in review.claims}
    result = []
    for number, answer in enumerate(answers, start=1):
        label = f"{prefix}{number}"
        opinion = opinions.get(label)
        result.append(
            Claim(
                **answer.model_dump(),
                label=label,
                problems=check_claim(answer, items),
                review=opinion.verdict if opinion else None,
                review_reason=opinion.reason if opinion else None,
            )
        )
    return result


NOT_REVIEWED = ReviewAnswer(claims=[], hypotheses=[])


def label_claims(analysis: AnalysisAnswer) -> list[tuple[str, ClaimAnswer]]:
    """The labels that the reviewer sees. They match the ones used in `assess`."""
    pairs = [(f"I{n}", claim) for n, claim in enumerate(analysis.impact, start=1)]
    for number, hypothesis in enumerate(analysis.hypotheses, start=1):
        pairs += [(f"H{number}C{n}", c) for n, c in enumerate(hypothesis.claims, start=1)]
    return pairs


def assess(
    analysis: AnalysisAnswer, review: ReviewAnswer, evidence: Sequence[Item], service: str
) -> tuple[list[Claim], list[Hypothesis]]:
    """Check every claim and give each hypothesis its confidence."""
    items = {item.label: item for item in evidence}
    opinions = {opinion.hypothesis: opinion for opinion in review.hypotheses}
    changes = _changes(evidence)
    first_error = _first_error(evidence, service)
    unknown_start = _start_unknown(evidence, service)
    hypotheses = []
    for number, answer in enumerate(analysis.hypotheses, start=1):
        label = f"H{number}"
        claims = _claims(answer.claims, f"{label}C", items, review)
        ordering = _ordering(answer.change_id, changes, first_error)
        confidence, reasons = _confidence(claims, items, ordering, opinions.get(label))
        if unknown_start and confidence is not Confidence.INSUFFICIENT:
            confidence = Confidence.TENTATIVE
            reasons.append("The start of the incident was not recorded, so its trigger is unknown.")
        hypotheses.append(
            Hypothesis(
                label=label,
                title=answer.title,
                mechanism=answer.mechanism,
                change_id=answer.change_id,
                claims=claims,
                missing=answer.missing,
                confidence=confidence,
                reasons=reasons,
            )
        )
    return _claims(analysis.impact, "I", items, review), hypotheses


def _start_unknown(items: Sequence[Item], service: str) -> bool:
    """Neither the logs nor the error rate of the service show how the incident began."""

    def missing(tool: str, window: str, metric: str | None = None) -> bool:
        starts = {
            datetime.fromisoformat(item.request[window]["start"]): item.result
            for item in items
            if item.tool == tool
            and item.request.get("service") == service
            and item.request.get("metric") == metric
        }
        if not starts:
            return False
        start = max(starts)
        return starts[start].status is e.ResultStatus.UNAVAILABLE or any(
            gap.start <= start < gap.end for gap in starts[start].gaps
        )

    return missing("summarize_logs", "window") and missing(
        "compare_windows", "incident", "error_rate"
    )


def _ordering(
    change_id: str | None, changes: dict[str, e.Change], first_error: datetime | None
) -> str | None:
    if change_id is None:
        return None
    change = changes.get(change_id)
    if change is None:
        return "The change it names was not found in the evidence."
    if first_error is not None and change.started_at > first_error:
        return "The change started after the first error."
    return None


def _confidence(
    claims: Sequence[Claim],
    items: dict[str, Item],
    ordering: str | None,
    opinion: HypothesisReview | None,
) -> tuple[Confidence, list[str]]:
    good = [c for c in claims if c.holds and c.review != "not_supported"]
    support_claims = [c for c in good if c.relation == "supports"]
    support = [items[c.evidence] for c in support_claims]
    if not support:
        return Confidence.INSUFFICIENT, ["No claim that supports it could be confirmed."]
    if ordering is not None:
        return Confidence.INSUFFICIENT, [ordering]
    if opinion is not None and opinion.decisive_contradiction:
        return Confidence.INSUFFICIENT, [f"Reviewer: {opinion.decisive_contradiction}"]

    reasons = []
    if len({item.subject for item in support}) < 2:
        reasons.append(ONE_SOURCE)
    full = {items[c.evidence].subject for c in support_claims if c.review != "partly"}
    if len(full) < 2 <= len({item.subject for item in support}):
        reasons.append("Reviewer: part of its support says less than claimed.")
    if not any(item.evidence_class is e.EvidenceClass.OBSERVATION for item in support):
        reasons.append("No measurement from the incident supports it.")
    if opinion is None:
        reasons.append("It was not reviewed.")
    else:
        if not opinion.mechanism_fits:
            reasons.append(f"Reviewer: the mechanism does not fit. {opinion.reason}")
        if opinion.alternative_still_possible:
            reasons.append(f"Reviewer: another cause is still possible. {opinion.reason}")
    return (Confidence.TENTATIVE if reasons else Confidence.SUPPORTED), reasons


def conclude(
    analysis: AnalysisAnswer, hypotheses: Sequence[Hypothesis]
) -> tuple[Diagnosis, Confidence]:
    """A probable cause needs the analyst, the checks and the reviewer to agree."""
    if not hypotheses:
        return Diagnosis.INCONCLUSIVE, Confidence.INSUFFICIENT
    top = hypotheses[0]
    rivals = [h for h in hypotheses[1:] if h.confidence is Confidence.SUPPORTED]
    if (
        analysis.conclusion == "probable_cause"
        and top.confidence is Confidence.SUPPORTED
        and not rivals
    ):
        return Diagnosis.PROBABLE_CAUSE, Confidence.SUPPORTED
    if top.confidence is Confidence.SUPPORTED:
        return Diagnosis.INCONCLUSIVE, Confidence.TENTATIVE
    return Diagnosis.INCONCLUSIVE, top.confidence


def needs_a_source(analysis: AnalysisAnswer, hypotheses: Sequence[Hypothesis]) -> bool:
    """Whether the analyst is sure and only a second source is missing. It may exist already."""
    return (
        analysis.conclusion == "probable_cause"
        and bool(hypotheses)
        and hypotheses[0].reasons == [ONE_SOURCE]
    )


def problems_of(impact: Sequence[Claim], hypotheses: Sequence[Hypothesis]) -> list[str]:
    """What the analyst is told before the one follow-up round."""
    claims = [*impact, *(claim for hypothesis in hypotheses for claim in hypothesis.claims)]
    found = [f"{c.label}: {' '.join(c.problems)}" for c in claims if not c.holds]
    found += [
        f"{c.label}: Reviewer: {c.review_reason}" for c in claims if c.review == "not_supported"
    ]
    return found + [f"{h.label}: {reason}" for h in hypotheses for reason in h.reasons]
