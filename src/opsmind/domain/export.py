"""Everything recorded about one run, in a stable format for evaluation outside the app."""

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from opsmind.domain.actions import ActionRecord
from opsmind.domain.evidence import SearchMode, ToolResult
from opsmind.domain.investigation import Diagnosis, Recovery, Report
from opsmind.domain.runs import RunStatus


class RunSettings(BaseModel):
    """What was asked for. The evidence shows which search really ran."""

    profile: Literal["roles", "single"] = "roles"
    memory: bool = True
    search_mode: SearchMode = "hybrid"
    rerank: bool = True


class Prices(BaseModel):
    """US dollars for one million tokens, as set in the configuration."""

    version: str
    input: Decimal
    output: Decimal


class ExportedRun(BaseModel):
    id: UUID
    kind: str
    status: RunStatus
    stop_reason: str | None
    diagnosis: Diagnosis | None
    recovery: Recovery
    settings: RunSettings
    request_id: str | None
    created_at: datetime
    finished_at: datetime | None


class ExportedIncident(BaseModel):
    id: UUID
    title: str
    description: str
    service: str
    environment: str
    window_start: datetime
    window_end: datetime


class ExportedDataset(BaseModel):
    """With these values the same data can be loaded again."""

    code: str
    version: int
    fingerprint: str
    seed: int
    clock: datetime


class ExportedEvent(BaseModel):
    seq: int
    component: str
    type: str
    summary: str
    at: datetime


class ExportedEvidence(BaseModel):
    id: UUID
    number: int
    tool: str
    evidence_class: str
    request: dict[str, Any]
    result: ToolResult
    dataset: str
    fingerprint: str
    duration_ms: int


class ExportedCall(BaseModel):
    purpose: str
    prompt_version: str
    provider: str
    requested_model: str
    actual_model: str | None
    outcome: str | None
    input_tokens: int | None
    output_tokens: int | None
    duration_ms: int | None


class ExportedReport(BaseModel):
    version: int
    created_at: datetime
    report: Report


class Timing(BaseModel):
    """Seconds. Waiting for a person is not counted as work."""

    queued: float | None
    waiting_for_approval: float
    working: float | None
    total: float | None


class RunExport(BaseModel):
    schema_version: Literal["1"] = "1"
    app_version: str
    synthetic: bool = True
    run: ExportedRun
    incident: ExportedIncident
    dataset: ExportedDataset | None
    timing: Timing
    prices: Prices | None
    cost_usd: Decimal | None = Field(description="Null when a price or a token count is unknown.")
    events: list[ExportedEvent]
    evidence: list[ExportedEvidence]
    model_calls: list[ExportedCall]
    reports: list[ExportedReport]
    proposal: ActionRecord | None


def timing(run: ExportedRun, events: Sequence[ExportedEvent]) -> Timing:
    starts = [event.at for event in events if event.type == "run_started"]
    waiting = 0.0
    for event in events:
        if event.type == "approval_needed":
            ends = [at for at in starts if at > event.at]
            end = ends[0] if ends else run.finished_at
            waiting += (end - event.at).total_seconds() if end else 0.0
    queued = (starts[0] - run.created_at).total_seconds() if starts else None
    total = (run.finished_at - run.created_at).total_seconds() if run.finished_at else None
    working = total - queued - waiting if total is not None and queued is not None else None
    return Timing(queued=queued, waiting_for_approval=waiting, working=working, total=total)


def cost(calls: Sequence[ExportedCall], prices: Prices | None) -> Decimal | None:
    if prices is None:
        return None
    total = Decimal(0)
    for call in calls:
        if call.input_tokens is None or call.output_tokens is None:
            return None
        total += call.input_tokens * prices.input + call.output_tokens * prices.output
    return total / 1_000_000
