"""Turns stored evidence into short lines of text. Models read these lines and quote from them."""

import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from opsmind.domain import evidence as e

SECRETS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email removed]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[\w.~+/=-]{8,}"), r"\1 [removed]"),
    (re.compile(r"(?i)\b(password|secret|token|api[_-]?key)(\s*[=:]\s*)\S+"), r"\1\2[removed]"),
    (re.compile(r"\b(?:sk|pk|ghp|xox[bp]|AKIA|AIza)[\w-]{12,}"), "[key removed]"),
]  # fmt: skip


def redact(text: str) -> str:
    """Removes the common shapes of secrets and addresses. It cannot recognise every one."""
    for pattern, replacement in SECRETS:
        text = pattern.sub(replacement, text)
    return text


class Item(BaseModel):
    """One row of the evidence ledger."""

    id: UUID
    number: int
    tool: str
    evidence_class: e.EvidenceClass
    request: dict[str, Any]
    result: e.ToolResult

    @property
    def label(self) -> str:
        return f"E{self.number}"

    @property
    def subject(self) -> str:
        """Where it was measured. Two items with the same subject are not independent."""
        service = self.request.get("service", "")
        if self.tool in {"summarize_logs", "search_logs"}:
            return f"logs:{service}"
        if self.tool in {"compare_windows", "get_metric_series"}:
            return f"metric:{service}:{self.request['metric']}"
        if self.evidence_class is e.EvidenceClass.CHANGE:
            return "changes"
        return self.evidence_class.value


def _time(at: datetime) -> str:
    return at.strftime("%H:%M:%S")


def _window(value: dict[str, str]) -> str:
    start, end = (datetime.fromisoformat(value[key]) for key in ("start", "end"))
    return f"{start:%Y-%m-%d %H:%M} to {end:%H:%M} UTC"


def heading(item: Item) -> str:
    request = item.request
    what = item.tool.replace("_", " ")
    if service := request.get("service"):
        what += f" of {service}"
    if metric := request.get("metric"):
        what += f", {metric}"
    if window := request.get("window") or request.get("incident"):
        what += f", {_window(window)}"
    return f"{item.label} [{item.evidence_class.value}] {what}"


def lines(item: Item) -> list[str]:
    result = item.result
    found: list[str] = []
    match result.status:
        case e.ResultStatus.ERROR:
            found.append(f"This check failed ({result.error_code}). Nothing is known.")
        case e.ResultStatus.UNAVAILABLE:
            found.append("Not recorded. Nothing is known.")
        case e.ResultStatus.EMPTY if item.evidence_class is e.EvidenceClass.HISTORICAL:
            found.append("No similar incident has been reviewed.")
        case e.ResultStatus.EMPTY:
            found.append("The source was recording and nothing matched.")
        case e.ResultStatus.OK:
            found += _data(result.data)
    found += [
        f"Not recorded from {_time(gap.start)} to {_time(gap.end)} UTC: {gap.reason}."
        for gap in result.gaps
    ]
    if result.truncated and item.evidence_class is not e.EvidenceClass.GUIDANCE:
        found.append("Only part of the matching records is shown.")
    return [redact(line) for line in found]


def _data(data: e.Data | None) -> list[str]:
    match data:
        case e.LogSummary(total=total, groups=groups, late_records=late):
            rows = [f"{total} log records in total."]
            for g in groups:
                code = f" {g.error_code}" if g.error_code else ""
                rows.append(
                    f"{g.level}{code}: {g.count} records from revision {g.revision}, "
                    f"first {_time(g.first_at)}, last {_time(g.last_at)} UTC."
                )
            return [*rows, f"{late} records arrived late."] if late else rows
        case e.LogRecords(records=records, total_matches=total):
            return [f"{total} records match. The first {len(records)}:"] + [
                f"{_time(r.at)} UTC {r.level} {r.error_code or ''} "
                f"revision {r.revision}: {r.message}"
                for r in records
            ]
        case e.Comparison(metric=metric, unit=unit, baseline=b, incident=i, median_ratio=ratio):
            rows = []
            for name, s in (("before the incident", b), ("during the incident", i)):
                values = (
                    f"median {s.median:g}, minimum {s.minimum:g}, maximum {s.maximum:g} {unit}"
                    if s
                    else "no data"
                )
                rows.append(f"{metric} {name}: {values}.")
            if ratio is not None:
                rows.append(f"The median during the incident is {ratio:g} times the one before.")
            return rows
        case e.MetricSeries(metric=metric, unit=unit, points=points):
            step = max(1, len(points) // 12)
            return [f"{metric} ({unit}), one value every {step} minutes:"] + [
                f"{_time(p.at)} UTC: {p.value:g}" for p in points[::step]
            ]
        case e.Changes(changes=changes):
            return [_change(change) for change in changes]
        case e.ChangeDiff(change=change, entries=entries):
            return [_change(change)] + [
                f"{x.key}: {x.before or 'not set'} became {x.after or 'removed'}." for x in entries
            ]
        case e.Passages(passages=passages):
            return [
                line
                for p in passages
                for line in (f"From {p.document} version {p.version}, {p.heading}:", *_text(p))
            ]
        case e.PassageText(passage=p):
            return _text(p)
        case e.Episodes(episodes=episodes):
            return [
                f"On {x.as_of:%Y-%m-%d}, {x.service}: {x.title}. Symptoms: {x.symptoms} "
                f"Cause: {x.cause} Outcome: {x.outcome} Caveats: {x.caveats or 'none given.'}"
                for x in episodes
            ]
    return []


def _text(passage: e.Passage) -> list[str]:
    return [line for line in passage.text.splitlines() if line.strip()]


def _change(c: e.Change) -> str:
    return (
        f"{c.id}: {c.change_type} of {c.service}, revision {c.revision}, "
        f"{_time(c.started_at)} to {_time(c.finished_at)} UTC. {c.summary}."
    )


def table(items: Sequence[Item]) -> str:
    return "\n\n".join("\n".join([heading(item), *lines(item)]) for item in items)
