"""Proposed simulated changes and reviewed incidents."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from opsmind.api.errors import request_id
from opsmind.api.incidents import IdempotencyKey, request_hash
from opsmind.api.sessions import ActorDep, DatabaseDep, require
from opsmind.domain.access import Actor, Role
from opsmind.domain.actions import ActionRecord
from opsmind.domain.errors import ConflictError
from opsmind.domain.investigation import Decided
from opsmind.persistence import accounts, actions, episodes
from opsmind.persistence.incidents import get_run, once

ApproverDep = Annotated[Actor, Depends(require(Role.APPROVER))]


class DecisionRequest(BaseModel):
    """Names exactly what was read, so nobody can approve something that has changed since."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: Decided
    version: int = Field(ge=1)
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    comment: str = Field(default="", max_length=1000)


class EpisodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    symptoms: str = Field(min_length=1, max_length=1000)
    cause: str = Field(min_length=1, max_length=1000)
    outcome: str = Field(min_length=1, max_length=1000)
    caveats: str = Field(default="", max_length=1000)


class EpisodeResponse(EpisodeRequest):
    id: UUID
    run_id: UUID
    incident_id: UUID
    report_version: int
    service: str
    as_of: datetime
    reviewed_by: str
    reviewed_at: datetime
    revoked_at: datetime | None


router = APIRouter(prefix="/api/v1", tags=["approvals"])


@router.get("/proposals")
async def list_proposals(actor: ActorDep, database: DatabaseDep) -> list[ActionRecord]:
    async with database.tenant(actor.tenant_id) as connection:
        return await actions.list_recent(connection)


@router.get("/runs/{run_id}/proposal")
async def get_proposal(run_id: UUID, actor: ActorDep, database: DatabaseDep) -> ActionRecord | None:
    """Null when the run proposed nothing, which is the usual case."""
    async with database.tenant(actor.tenant_id) as connection:
        await get_run(connection, run_id)
        return await actions.find(connection, run_id)


@router.post("/proposals/{proposal_id}/decision")
async def decide(
    proposal_id: UUID,
    body: DecisionRequest,
    key: IdempotencyKey,
    request: Request,
    actor: ApproverDep,
    database: DatabaseDep,
) -> ActionRecord:
    async def record(outcome: str) -> None:
        async with database.tenant(actor.tenant_id) as connection:
            await accounts.audit(
                connection,
                "proposal.decide",
                outcome,
                request_id=request_id(request),
                actor=actor,
                resource_id=proposal_id,
            )

    try:
        async with database.tenant(actor.tenant_id) as connection:

            async def create() -> UUID:
                await actions.decide(
                    connection,
                    actor,
                    proposal_id,
                    body.decision,
                    body.version,
                    body.digest,
                    body.comment,
                )
                await accounts.audit(
                    connection,
                    f"proposal.{body.decision}",
                    "allowed",
                    request_id=request_id(request),
                    actor=actor,
                    resource_id=proposal_id,
                )
                return proposal_id

            await once(
                connection,
                actor,
                "proposal.decide",
                key,
                request_hash(str(proposal_id), body.model_dump_json()),
                create,
            )
            return await actions.get(connection, proposal_id)
    except ConflictError:
        await record("denied")  # in its own transaction, because the first one was undone
        raise


@router.get("/episodes")
async def list_episodes(actor: ActorDep, database: DatabaseDep) -> list[EpisodeResponse]:
    async with database.tenant(actor.tenant_id) as connection:
        rows = await episodes.list_episodes(connection)
    return [EpisodeResponse.model_validate(dict(row)) for row in rows]


@router.post("/runs/{run_id}/episode", status_code=201)
async def add_episode(
    run_id: UUID,
    body: EpisodeRequest,
    key: IdempotencyKey,
    request: Request,
    actor: ApproverDep,
    database: DatabaseDep,
) -> EpisodeResponse:
    async with database.tenant(actor.tenant_id) as connection:

        async def create() -> UUID:
            created = await episodes.add(connection, actor, run_id, body.model_dump())
            await accounts.audit(
                connection,
                "episode.review",
                "allowed",
                request_id=request_id(request),
                actor=actor,
                resource_id=created,
            )
            return created

        episode_id, _ = await once(
            connection,
            actor,
            "episode.review",
            key,
            request_hash(str(run_id), body.model_dump_json()),
            create,
        )
        row = await episodes.get(connection, episode_id)
    return EpisodeResponse.model_validate(dict(row))


@router.post("/episodes/{episode_id}/revoke")
async def revoke_episode(
    episode_id: UUID, request: Request, actor: ApproverDep, database: DatabaseDep
) -> EpisodeResponse:
    async with database.tenant(actor.tenant_id) as connection:
        await episodes.revoke(connection, actor, episode_id)
        await accounts.audit(
            connection,
            "episode.revoke",
            "allowed",
            request_id=request_id(request),
            actor=actor,
            resource_id=episode_id,
        )
        row = await episodes.get(connection, episode_id)
    return EpisodeResponse.model_validate(dict(row))
