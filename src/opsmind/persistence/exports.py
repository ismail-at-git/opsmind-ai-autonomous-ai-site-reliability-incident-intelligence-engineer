"""Collects everything recorded about one run."""

from importlib.metadata import version
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from opsmind.domain.export import (
    ExportedCall,
    ExportedDataset,
    ExportedEvent,
    ExportedEvidence,
    ExportedIncident,
    ExportedReport,
    ExportedRun,
    Prices,
    RunExport,
    RunSettings,
    cost,
    timing,
)
from opsmind.persistence import actions, evidence
from opsmind.persistence.incidents import get_incident, get_run


async def export_run(connection: AsyncConnection, run_id: UUID, prices: Prices | None) -> RunExport:
    row = dict(await get_run(connection, run_id))
    run = ExportedRun.model_validate({**row, "settings": RunSettings.model_validate(row)})
    incident = await get_incident(connection, row["incident_id"])

    async def rows(sql: str) -> list[dict[str, object]]:
        found = await connection.execute(text(sql), {"run": run_id})
        return [dict(item) for item in found.mappings()]

    events = [
        ExportedEvent.model_validate(item)
        for item in await rows(
            "SELECT seq, component, type, summary, at FROM opsmind.run_events "
            "WHERE run_id = :run ORDER BY seq"
        )
    ]
    calls = [
        ExportedCall.model_validate(item)
        for item in await rows(
            "SELECT purpose, prompt_version, provider, requested_model, actual_model, outcome, "
            "input_tokens, output_tokens, duration_ms FROM opsmind.model_calls "
            "WHERE run_id = :run ORDER BY started_at, id"
        )
    ]
    reports = await rows(
        "SELECT version, created_at, body AS report FROM opsmind.reports "
        "WHERE run_id = :run ORDER BY version"
    )
    datasets = await rows(
        "SELECT p.code, p.version, p.fingerprint, p.seed, p.clock FROM opsmind.runs r "
        "JOIN opsmind.incidents i ON i.id = r.incident_id "
        "JOIN opsmind.snapshots p ON p.id = i.snapshot_id WHERE r.id = :run"
    )
    return RunExport(
        app_version=version("opsmind"),
        dataset=ExportedDataset.model_validate(datasets[0]) if datasets else None,
        run=run,
        incident=ExportedIncident.model_validate(dict(incident)),
        timing=timing(run, events),
        prices=prices,
        cost_usd=cost(calls, prices),
        events=events,
        evidence=[
            ExportedEvidence.model_validate({**item, "evidence_class": item["class"]})
            for item in await evidence.list_evidence(connection, run_id)
        ],
        model_calls=calls,
        reports=[ExportedReport.model_validate(item) for item in reports],
        proposal=await actions.find(connection, run_id),
    )
