"""Incidents, runs and run events."""

import base64
import binascii
import hashlib
from datetime import datetime, timedelta
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from opsmind.api.errors import ApiError, request_id
from opsmind.api.sessions import ActorDep, DatabaseDep, require
from opsmind.domain.access import Actor, Role
from opsmind.domain.evidence import SearchMode
from opsmind.domain.export import RunSettings
from opsmind.domain.investigation import Diagnosis, Recovery
from opsmind.domain.runs import RunStatus
from opsmind.persistence import accounts, evidence, incidents

MAX_WINDOW = timedelta(days=7)

Severity = Literal["sev1", "sev2", "sev3", "sev4"]
RunKind = Literal["queue_diagnostic", "evidence_collection", "investigation"]
Profile = Literal["roles", "single"]
InvestigatorDep = Annotated[Actor, Depends(require(Role.INVESTIGATOR))]
IdempotencyKey = Annotated[
    str, Header(alias="Idempotency-Key", min_length=8, max_length=100, pattern=r"^[\w-]+$")
]


class ServiceResponse(BaseModel):
    id: UUID
    name: str


class IncidentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    service_id: UUID
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)
    environment: Literal["simulation"] = "simulation"
    reported_severity: Severity
    window_start: AwareDatetime
    window_end: AwareDatetime
    # The synthetic dataset to investigate. Without one, no evidence can be collected.
    snapshot_id: UUID | None = None

    @model_validator(mode="after")
    def _check_window(self) -> Self:
        if self.window_start >= self.window_end:
            raise ValueError("the window must end after it starts")
        if self.window_end - self.window_start > MAX_WINDOW:
            raise ValueError("the window can cover at most 7 days")
        return self


class IncidentResponse(BaseModel):
    id: UUID
    service_id: UUID
    service: str
    title: str
    description: str
    environment: str
    reported_severity: Severity
    window_start: datetime
    window_end: datetime
    created_at: datetime
    snapshot_id: UUID | None
    latest_run_status: RunStatus | None


class IncidentPage(BaseModel):
    items: list[IncidentResponse]
    next_cursor: str | None


class RunRequest(RunSettings):
    """The settings are for comparing investigations. Their defaults are the recommended ones."""

    model_config = ConfigDict(extra="forbid")

    kind: RunKind


class RunResponse(BaseModel):
    id: UUID
    incident_id: UUID
    kind: RunKind
    profile: Profile
    status: RunStatus
    memory: bool
    search_mode: SearchMode
    rerank: bool
    diagnosis: Diagnosis | None
    recovery: Recovery
    stop_reason: str | None
    last_seq: int
    attempts: int
    cancel_requested: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class EventResponse(BaseModel):
    seq: int
    component: str
    type: str
    summary: str
    at: datetime


def _encode_cursor(at: datetime, identifier: UUID) -> str:
    return base64.urlsafe_b64encode(f"{at.isoformat()}|{identifier}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        at, identifier = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        parsed = datetime.fromisoformat(at)
        if parsed.tzinfo is None:
            raise ValueError
        return parsed, UUID(identifier)
    except (ValueError, binascii.Error):
        raise ApiError(422, "bad_cursor", "This page link is not valid.") from None


def request_hash(*parts: str) -> bytes:
    return hashlib.sha256("\0".join(parts).encode()).digest()


router = APIRouter(prefix="/api/v1", tags=["incidents"])


@router.get("/services")
async def list_services(actor: ActorDep, database: DatabaseDep) -> list[ServiceResponse]:
    async with database.tenant(actor.tenant_id) as connection:
        rows = await incidents.list_services(connection)
    return [ServiceResponse.model_validate(dict(row)) for row in rows]


@router.post("/incidents", status_code=201)
async def create_incident(
    body: IncidentRequest,
    key: IdempotencyKey,
    request: Request,
    response: Response,
    actor: InvestigatorDep,
    database: DatabaseDep,
) -> IncidentResponse:
    async with database.tenant(actor.tenant_id) as connection:

        async def create() -> UUID:
            if body.snapshot_id is not None and not await evidence.dataset_matches(
                connection, body.snapshot_id, body.service_id, body.window_start, body.window_end
            ):
                raise ApiError(
                    422, "dataset_mismatch", "The dataset does not cover this service and window."
                )
            new = incidents.NewIncident(**body.model_dump())
            created = await incidents.insert_incident(connection, actor, new)
            await accounts.audit(
                connection,
                "incident.create",
                "allowed",
                request_id=request_id(request),
                actor=actor,
                resource_id=created,
            )
            return created

        incident_id, new = await incidents.once(
            connection, actor, "incident.create", key, request_hash(body.model_dump_json()), create
        )
        row = await incidents.get_incident(connection, incident_id)
    if not new:
        response.status_code = 200
    return IncidentResponse.model_validate(dict(row))


@router.get("/incidents")
async def list_incidents(
    actor: ActorDep,
    database: DatabaseDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    service_id: UUID | None = None,
    severity: Severity | None = None,
) -> IncidentPage:
    before = _decode_cursor(cursor) if cursor else None
    async with database.tenant(actor.tenant_id) as connection:
        rows = await incidents.list_incidents(connection, limit + 1, before, service_id, severity)
    items = [IncidentResponse.model_validate(dict(row)) for row in rows[:limit]]
    more = len(rows) > limit
    return IncidentPage(
        items=items,
        next_cursor=_encode_cursor(items[-1].created_at, items[-1].id) if more else None,
    )


@router.get("/incidents/{incident_id}")
async def get_incident(
    incident_id: UUID, actor: ActorDep, database: DatabaseDep
) -> IncidentResponse:
    async with database.tenant(actor.tenant_id) as connection:
        row = await incidents.get_incident(connection, incident_id)
    return IncidentResponse.model_validate(dict(row))


@router.post("/incidents/{incident_id}/runs", status_code=202)
async def create_run(
    incident_id: UUID,
    body: RunRequest,
    key: IdempotencyKey,
    request: Request,
    response: Response,
    actor: InvestigatorDep,
    database: DatabaseDep,
) -> RunResponse:
    async with database.tenant(actor.tenant_id) as connection:

        async def create() -> UUID:
            if body.kind == "investigation" and not request.app.state.ai.key_present:
                raise ApiError(409, "ai_not_configured", "No AI model has been set up.")
            created = await incidents.insert_run(
                connection, actor, incident_id, body.kind, body, request_id(request)
            )
            await accounts.audit(
                connection,
                "run.create",
                "allowed",
                request_id=request_id(request),
                actor=actor,
                resource_id=created,
            )
            return created

        run_id, new = await incidents.once(
            connection,
            actor,
            "run.create",
            key,
            request_hash(str(incident_id), body.model_dump_json()),
            create,
        )
        row = await incidents.get_run(connection, run_id)
    if not new:
        response.status_code = 200
    return RunResponse.model_validate(dict(row))


@router.get("/incidents/{incident_id}/runs")
async def list_runs(incident_id: UUID, actor: ActorDep, database: DatabaseDep) -> list[RunResponse]:
    async with database.tenant(actor.tenant_id) as connection:
        rows = await incidents.list_runs(connection, incident_id)
    return [RunResponse.model_validate(dict(row)) for row in rows]


@router.get("/runs/{run_id}")
async def get_run(run_id: UUID, actor: ActorDep, database: DatabaseDep) -> RunResponse:
    async with database.tenant(actor.tenant_id) as connection:
        row = await incidents.get_run(connection, run_id)
    return RunResponse.model_validate(dict(row))


@router.post("/runs/{run_id}/cancel", status_code=202)
async def cancel_run(
    run_id: UUID, request: Request, actor: InvestigatorDep, database: DatabaseDep
) -> RunResponse:
    async with database.tenant(actor.tenant_id) as connection:
        await incidents.cancel_run(connection, actor, run_id)
        await accounts.audit(
            connection,
            "run.cancel",
            "allowed",
            request_id=request_id(request),
            actor=actor,
            resource_id=run_id,
        )
        row = await incidents.get_run(connection, run_id)
    return RunResponse.model_validate(dict(row))


@router.get("/runs/{run_id}/events")
async def list_events(
    run_id: UUID,
    actor: ActorDep,
    database: DatabaseDep,
    after_seq: Annotated[int, Query(ge=0, le=2_000_000_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[EventResponse]:
    async with database.tenant(actor.tenant_id) as connection:
        rows = await incidents.list_events(connection, run_id, after_seq, limit)
    return [EventResponse.model_validate(dict(row)) for row in rows]
