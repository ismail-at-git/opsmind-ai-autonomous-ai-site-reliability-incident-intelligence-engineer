"""Timing, cost and log format."""

import json
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from opsmind.domain.export import (
    ExportedCall,
    ExportedEvent,
    ExportedRun,
    Prices,
    RunExport,
    RunSettings,
    cost,
    timing,
)
from opsmind.domain.runs import RunStatus
from opsmind.logs import JsonLines, run_context

START = datetime(2026, 1, 1, tzinfo=UTC)
PRICES = Prices(version="test", input=Decimal(2), output=Decimal(10))


def call(tokens: int | None) -> ExportedCall:
    return ExportedCall(
        purpose="plan", prompt_version="1", provider="p", requested_model="m", actual_model="m",
        outcome="ok", input_tokens=tokens, output_tokens=tokens, duration_ms=1,
    )  # fmt: skip


def test_waiting_for_a_person_is_not_counted_as_work() -> None:
    def event(type_: str, seconds: int) -> ExportedEvent:
        at = START + timedelta(seconds=seconds)
        return ExportedEvent(seq=1, component="c", type=type_, summary="s", at=at)

    run = ExportedRun(
        id=UUID(int=1), kind="investigation", status=RunStatus.COMPLETED, stop_reason=None,
        diagnosis=None, recovery="not_attempted", settings=RunSettings(), request_id=None,
        created_at=START, finished_at=START + timedelta(seconds=100),
    )  # fmt: skip
    found = timing(
        run, [event("run_started", 5), event("approval_needed", 20), event("run_started", 90)]
    )
    assert (found.queued, found.waiting_for_approval, found.working) == (5, 70, 25)


def test_a_cost_is_unknown_rather_than_wrong() -> None:
    assert cost([call(500_000)], PRICES) == 6
    assert cost([call(500_000)], None) is None
    assert cost([call(500_000), call(None)], PRICES) is None


def test_a_log_line_is_json_with_the_run() -> None:
    record = logging.LogRecord("x", logging.INFO, "f", 1, "two\nlines %s", ("a",), None)
    record.fields = {"status": 200}
    token = run_context.set("r1")
    try:
        text = JsonLines().format(record)
    finally:
        run_context.reset(token)
    line = json.loads(text)
    assert "\n" not in text
    assert (line["message"], line["run_id"], line["status"]) == ("two\nlines a", "r1", 200)


def test_the_published_schema_is_current() -> None:
    """If this fails: python -m opsmind schema > docs/schemas/run-export.v1.json"""
    published = json.loads(Path("docs/schemas/run-export.v1.json").read_text(encoding="utf-8"))
    assert published == RunExport.model_json_schema()
