"""Datasets and collected evidence."""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import RowMapping

from opsmind.api.sessions import ActorDep, DatabaseDep
from opsmind.domain.evidence import EvidenceClass, ToolResult
from opsmind.domain.export import RunExport
from opsmind.domain.investigation import Report
from opsmind.markdown import render
from opsmind.persistence import evidence, investigations
from opsmind.persistence.exports import export_run


class DatasetResponse(BaseModel):
    """Synthetic data to investigate. It says what was reported, not what went wrong."""

    id: UUID
    code: str
    version: int
    service_id: UUID
    service: str
    reported_symptoms: str
    window_start: datetime
    window_end: datetime


class EvidenceResponse(BaseModel):
    id: UUID
    run_id: UUID
    number: int
    evidence_class: EvidenceClass
    tool: str
    request: dict[str, Any]
    result: ToolResult
    dataset: str
    synthetic: bool = True
    fingerprint: str
    duration_ms: int
    collected_at: datetime


def _evidence(row: RowMapping) -> EvidenceResponse:
    return EvidenceResponse.model_validate({**row, "evidence_class": row["class"]})


router = APIRouter(prefix="/api/v1", tags=["evidence"])


@router.get("/datasets")
async def list_datasets(actor: ActorDep, database: DatabaseDep) -> list[DatasetResponse]:
    async with database.tenant(actor.tenant_id) as connection:
        rows = await evidence.list_datasets(connection)
    return [DatasetResponse.model_validate(dict(row)) for row in rows]


@router.get("/runs/{run_id}/evidence")
async def list_evidence(
    run_id: UUID, actor: ActorDep, database: DatabaseDep
) -> list[EvidenceResponse]:
    async with database.tenant(actor.tenant_id) as connection:
        rows = await evidence.list_evidence(connection, run_id)
    return [_evidence(row) for row in rows]


@router.get("/evidence/{evidence_id}")
async def get_evidence(
    evidence_id: UUID, actor: ActorDep, database: DatabaseDep
) -> EvidenceResponse:
    async with database.tenant(actor.tenant_id) as connection:
        return _evidence(await evidence.get_evidence(connection, evidence_id))


Version = Annotated[int | None, Query(ge=1, le=100)]


class ReportResponse(BaseModel):
    run_id: UUID
    version: int
    created_at: datetime
    report: Report


@router.get("/runs/{run_id}/report")
async def get_report(
    run_id: UUID, actor: ActorDep, database: DatabaseDep, version: Version = None
) -> ReportResponse:
    """The newest version, unless an older one is asked for."""
    async with database.tenant(actor.tenant_id) as connection:
        row = await investigations.get_report(connection, run_id, version)
    return ReportResponse(
        run_id=run_id,
        version=row["version"],
        created_at=row["created_at"],
        report=Report.model_validate(row["body"]),
    )


@router.get("/runs/{run_id}/report.md", response_class=Response)
async def export_report(
    run_id: UUID, actor: ActorDep, database: DatabaseDep, version: Version = None
) -> Response:
    async with database.tenant(actor.tenant_id) as connection:
        row = await investigations.get_report(connection, run_id, version)
        items = await evidence.list_evidence(connection, run_id)
    dataset = items[0]["dataset"] if items else "unknown"
    text = render(run_id, row["version"], dataset, Report.model_validate(row["body"]), items)
    name = f"opsmind-report-{str(run_id)[:8]}-v{row['version']}.md"
    return Response(
        text,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/runs/{run_id}/export")
async def export(
    run_id: UUID, request: Request, response: Response, actor: ActorDep, database: DatabaseDep
) -> RunExport:
    """Everything recorded about the run, for evaluation outside the app."""
    async with database.tenant(actor.tenant_id) as connection:
        result = await export_run(connection, run_id, request.app.state.prices)
    name = f"opsmind-run-{str(run_id)[:8]}.json"
    response.headers["Content-Disposition"] = f'attachment; filename="{name}"'
    return result
