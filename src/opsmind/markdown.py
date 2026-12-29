"""Writes a report as Markdown. All text in it is escaped, because people and models wrote it."""

import html
import re
from collections.abc import Iterable, Sequence
from uuid import UUID

from sqlalchemy import RowMapping

from opsmind.domain.investigation import Claim, Report

SPECIAL = re.compile(r"([\\`*_\[\]#|~!])")


def plain(value: object) -> str:
    """Text that no Markdown viewer turns into markup, a link or HTML."""
    text = html.escape(" ".join(str(value).split()), quote=False)
    return SPECIAL.sub(r"\\\1", text).replace("://", ":&#47;&#47;")


def _list(title: str, items: Iterable[str]) -> list[str]:
    rows = [f"- {item}" for item in items]
    return [f"## {title}", "", *rows, ""] if rows else []


def _claims(claims: Sequence[Claim]) -> list[str]:
    rows = []
    for claim in claims:
        state = "For" if claim.relation == "supports" else "Against"
        if not claim.holds:
            state = f"Not used ({plain(' '.join(claim.problems))})"
        rows.append(f"- {state}: {plain(claim.statement)} [{plain(claim.evidence)}]")
        rows.append(f"  - Quoted: {plain(claim.quote)}")
    return rows


def _action(report: Report) -> list[str]:
    action = report.action
    if action is None:
        return ["No change was proposed or made.", ""]
    rows = [
        f"- Proposed: set {plain(action.setting)} of {plain(action.service)} from "
        f"{plain(action.current_value)} to {plain(action.new_value)}, in the simulation only",
        f"- Decision: {action.decision or 'none before it expired'}",
        f"- Result: {(action.outcome or 'unknown').replace('_', ' ')}. "
        f"{plain(action.reason or '')}",
    ]
    for m in action.measured or []:
        after = "not measured" if m.after is None else f"{m.after:g}"
        rows.append(
            f"- {plain(m.metric)}: {m.before:g} before, {m.during:g} during, {after} afterwards "
            f"({m.unit})"
        )
    return [*rows, ""]


def render(
    run_id: UUID, version: int, dataset: str, report: Report, evidence: Sequence[RowMapping]
) -> str:
    out = [
        f"# Incident report: {plain(report.service)}",
        "",
        "**Synthetic data from a simulation.**",
        "",
        plain(report.summary),
        "",
        f"- Diagnosis: {report.diagnosis.value.replace('_', ' ')}",
        f"- Confidence: {report.confidence.value.replace('_', ' ')} (rules, not a probability)",
        f"- Recovery: {report.recovery.replace('_', ' ')}",
        f"- Window: {report.window_start:%Y-%m-%d %H:%M} to {report.window_end:%Y-%m-%d %H:%M} UTC",
        f"- Reported: {plain(report.reported)}",
        f"- Report: version {version}, {report.stage}",
        "",
        "## Measured impact",
        "",
        *(_claims(report.impact) or ["None was established."]),
        "",
        *_list(
            "Timeline",
            (
                f"{entry.at:%Y-%m-%d %H:%M:%S} UTC: {plain(entry.event)}"
                + (f" [{plain(entry.evidence)}]" if entry.evidence else "")
                for entry in report.timeline
            ),
        ),
        "## Possible causes",
        "",
    ]
    for h in report.hypotheses:
        out += [
            f"### {plain(h.label)}: {plain(h.title)} ({h.confidence.value.replace('_', ' ')})",
            "",
            plain(h.mechanism),
            "",
            *_claims(h.claims),
            *(f"- Confidence is not higher: {plain(reason)}" for reason in h.reasons),
            *(f"- Would settle it: {plain(item)}" for item in h.missing),
            "",
        ]
    out += _list("Missing data", (f"[{plain(g.label)}] {plain(g.note)}" for g in report.gaps))
    out += _list(
        "Recommendations",
        (
            f"{plain(r.action)} Reason: {plain(r.reason)} Risk: {plain(r.risk)} "
            f"Undo: {plain(r.rollback)} Check: {plain(r.verification)} "
            f"[{plain(', '.join(r.evidence))}] Owner: not assigned."
            for r in report.recommendations
        ),
    )
    out += ["## Change and approval", "", *_action(report)]
    out += _list("Warnings", map(plain, report.warnings))
    models = ", ".join(report.usage.models) or "no model"
    tokens = report.usage.input_tokens + report.usage.output_tokens
    out += [
        "## Origin",
        "",
        f"- Run {run_id}, profile {plain(report.profile)}, dataset {plain(dataset)}",
        f"- {report.usage.calls} AI calls to {plain(models)}, "
        f"{tokens} tokens, {report.usage.unknown_calls} calls of unknown size",
        *(
            f"- E{row['number']}: {plain(row['tool'])}, {row['status']}, "
            f"SHA-256 {row['fingerprint'][:16]}"
            for row in evidence
        ),
        "",
    ]
    return "\n".join([*out, *_list("Limits", map(plain, report.limitations))])
