"""Reviewed incidents. A person writes or corrects every word before anything is remembered."""

from uuid import UUID

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection

from opsmind.domain.access import Actor
from opsmind.domain.errors import ConflictError, NotFoundError
from opsmind.domain.runs import RunStatus
from opsmind.persistence.incidents import get_run

EPISODE = (
    "SELECT v.id, v.run_id, r.incident_id, v.report_version, v.service, v.as_of, v.title, "
    "v.symptoms, v.cause, v.outcome, v.caveats, reviewer.email AS reviewed_by, v.reviewed_at, "
    "v.revoked_at FROM opsmind.episodes v JOIN opsmind.runs r ON r.id = v.run_id "
    "JOIN opsmind.users reviewer ON reviewer.id = v.reviewed_by "
)


async def list_episodes(connection: AsyncConnection) -> list[RowMapping]:
    rows = await connection.execute(text(EPISODE + "ORDER BY v.reviewed_at DESC LIMIT 100"))
    return list(rows.mappings())


async def get(connection: AsyncConnection, episode_id: UUID) -> RowMapping:
    rows = await connection.execute(text(EPISODE + "WHERE v.id = :id"), {"id": episode_id})
    row = rows.mappings().one_or_none()
    if row is None:
        raise NotFoundError("Reviewed incident not found.")
    return row


async def add(
    connection: AsyncConnection, actor: Actor, run_id: UUID, words: dict[str, str]
) -> UUID:
    """`words` holds title, symptoms, cause, outcome and caveats."""
    run = await get_run(connection, run_id)
    if not RunStatus(run["status"]).finished:
        raise ConflictError("run_active", "This run has not finished yet.")
    created: UUID | None = await connection.scalar(
        text(
            "INSERT INTO opsmind.episodes (tenant_id, run_id, report_version, snapshot_id, "
            "service, as_of, title, symptoms, cause, outcome, caveats, reviewed_by) "
            "SELECT :tenant, r.id, max(p.version), i.snapshot_id, s.name, i.window_end, :title, "
            ":symptoms, :cause, :outcome, :caveats, :user FROM opsmind.runs r "
            "JOIN opsmind.reports p ON p.run_id = r.id "
            "JOIN opsmind.incidents i ON i.id = r.incident_id "
            "JOIN opsmind.services s ON s.id = i.service_id WHERE r.id = :run "
            "GROUP BY r.id, i.snapshot_id, s.name, i.window_end "
            "ON CONFLICT (run_id) WHERE revoked_at IS NULL DO NOTHING RETURNING id"
        ),
        {**words, "tenant": actor.tenant_id, "user": actor.user_id, "run": run_id},
    )
    if created is None:
        raise ConflictError("cannot_review", "This run has no report, or was already reviewed.")
    return created


async def revoke(connection: AsyncConnection, actor: Actor, episode_id: UUID) -> None:
    """From now on no investigation can find it. Repeating this changes nothing."""
    await get(connection, episode_id)
    await connection.execute(
        text(
            "UPDATE opsmind.episodes SET revoked_by = :user, revoked_at = now() "
            "WHERE id = :id AND revoked_at IS NULL"
        ),
        {"id": episode_id, "user": actor.user_id},
    )
