"""Incidents, runs and events as the API sees them. Every call needs a tenant transaction."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection

from opsmind.domain.access import Actor
from opsmind.domain.errors import ConflictError, NotFoundError
from opsmind.domain.export import RunSettings
from opsmind.domain.runs import RunStatus

INCIDENT = (
    "SELECT i.id, i.title, i.description, i.environment, i.reported_severity, i.window_start, "
    "i.window_end, i.created_at, i.service_id, s.name AS service, i.snapshot_id, "
    "(SELECT r.status FROM opsmind.runs r WHERE r.incident_id = i.id "
    " ORDER BY r.created_at DESC, r.id DESC LIMIT 1) AS latest_run_status "
    "FROM opsmind.incidents i JOIN opsmind.services s ON s.id = i.service_id "
)
RUN = (
    "SELECT r.id, r.incident_id, r.kind, r.status, r.stop_reason, r.last_seq, r.created_at, "
    "r.started_at, r.finished_at, r.profile, r.diagnosis, r.memory, r.recovery, "
    "r.search_mode, r.rerank, r.request_id, "
    "j.attempts, j.cancel_requested "
    "FROM opsmind.runs r JOIN opsmind.jobs j ON j.run_id = r.id "
)


@dataclass(frozen=True)
class NewIncident:
    service_id: UUID
    title: str
    description: str
    environment: str
    reported_severity: str
    window_start: datetime
    window_end: datetime
    snapshot_id: UUID | None


async def _rows(connection: AsyncConnection, sql: str, values: dict[str, Any]) -> list[RowMapping]:
    return list((await connection.execute(text(sql), values)).mappings())


async def list_services(connection: AsyncConnection) -> list[RowMapping]:
    return await _rows(connection, "SELECT id, name FROM opsmind.services ORDER BY name", {})


async def list_incidents(
    connection: AsyncConnection,
    limit: int,
    before: tuple[datetime, UUID] | None,
    service_id: UUID | None = None,
    severity: str | None = None,
) -> list[RowMapping]:
    return await _rows(
        connection,
        INCIDENT + "WHERE (CAST(:at AS timestamptz) IS NULL OR (i.created_at, i.id) < (:at, :id)) "
        "AND (CAST(:service AS uuid) IS NULL OR i.service_id = :service) "
        "AND (CAST(:severity AS text) IS NULL OR i.reported_severity = :severity) "
        "ORDER BY i.created_at DESC, i.id DESC LIMIT :n",
        {
            "n": limit,
            "at": before[0] if before else None,
            "id": before[1] if before else None,
            "service": service_id,
            "severity": severity,
        },
    )


async def get_incident(connection: AsyncConnection, incident_id: UUID) -> RowMapping:
    rows = await _rows(connection, INCIDENT + "WHERE i.id = :id", {"id": incident_id})
    if not rows:
        raise NotFoundError("Incident not found.")
    return rows[0]


async def list_runs(connection: AsyncConnection, incident_id: UUID) -> list[RowMapping]:
    await get_incident(connection, incident_id)
    return await _rows(
        connection,
        RUN + "WHERE r.incident_id = :id ORDER BY r.created_at DESC, r.id DESC LIMIT 50",
        {"id": incident_id},
    )


async def get_run(connection: AsyncConnection, run_id: UUID) -> RowMapping:
    rows = await _rows(connection, RUN + "WHERE r.id = :id", {"id": run_id})
    if not rows:
        raise NotFoundError("Run not found.")
    return rows[0]


async def list_events(
    connection: AsyncConnection, run_id: UUID, after_seq: int, limit: int
) -> list[RowMapping]:
    await get_run(connection, run_id)
    return await _rows(
        connection,
        "SELECT seq, component, type, summary, at FROM opsmind.run_events "
        "WHERE run_id = :run AND seq > :after ORDER BY seq LIMIT :n",
        {"run": run_id, "after": after_seq, "n": limit},
    )


async def once(
    connection: AsyncConnection,
    actor: Actor,
    operation: str,
    key: str,
    request_hash: bytes,
    create: Callable[[], Awaitable[UUID]],
) -> tuple[UUID, bool]:
    """Create a resource once per key. Returns its ID and whether it is new.

    A simultaneous duplicate waits on the primary key until the first request commits.
    """
    scope = {"t": actor.tenant_id, "u": actor.user_id, "o": operation, "k": key}
    inserted = await connection.scalar(
        text(
            "INSERT INTO opsmind.idempotency_keys "
            "(tenant_id, user_id, operation, key, request_hash) VALUES (:t, :u, :o, :k, :hash) "
            "ON CONFLICT DO NOTHING RETURNING key"
        ),
        {**scope, "hash": request_hash},
    )
    where = "WHERE tenant_id = :t AND user_id = :u AND operation = :o AND key = :k"
    if inserted is None:
        row = (
            await connection.execute(
                text(f"SELECT request_hash, resource_id FROM opsmind.idempotency_keys {where}"),
                scope,
            )
        ).one()
        if bytes(row.request_hash) != request_hash:
            raise ConflictError(
                "idempotency_conflict", "This Idempotency-Key was used for a different request."
            )
        return row.resource_id, False
    resource_id = await create()
    await connection.execute(
        text(f"UPDATE opsmind.idempotency_keys SET resource_id = :id {where}"),
        {**scope, "id": resource_id},
    )
    return resource_id, True


async def insert_incident(connection: AsyncConnection, actor: Actor, new: NewIncident) -> UUID:
    known = await connection.scalar(
        text("SELECT 1 FROM opsmind.services WHERE id = :id"), {"id": new.service_id}
    )
    if known is None:
        raise NotFoundError("Service not found.")
    created: UUID = (
        await connection.execute(
            text(
                "INSERT INTO opsmind.incidents (tenant_id, service_id, title, description, "
                "environment, reported_severity, window_start, window_end, "
                "snapshot_id, created_by) VALUES "
                "(:tenant, :service_id, :title, :description, :environment, :reported_severity, "
                ":window_start, :window_end, :snapshot_id, :user) RETURNING id"
            ),
            {**vars(new), "tenant": actor.tenant_id, "user": actor.user_id},
        )
    ).scalar_one()
    return created


async def append_event(
    connection: AsyncConnection,
    tenant_id: UUID,
    run_id: UUID,
    effect_key: str,
    component: str,
    type_: str,
    summary: str,
) -> bool:
    """Add the next event. Returns False if this effect was already recorded.

    Updating the run row first makes writers for one run take turns, so numbers have no gaps.
    """
    known = await connection.scalar(
        text(
            "SELECT EXISTS (SELECT FROM opsmind.run_events e WHERE e.run_id = r.id "
            "AND e.effect_key = :key) FROM opsmind.runs r WHERE r.id = :run FOR UPDATE OF r"
        ),
        {"run": run_id, "key": effect_key},
    )
    if known:
        return False
    await connection.execute(
        text(
            "WITH next AS (UPDATE opsmind.runs SET last_seq = last_seq + 1 WHERE id = :run "
            "RETURNING last_seq) INSERT INTO opsmind.run_events "
            "(tenant_id, run_id, seq, effect_key, component, type, summary) "
            "SELECT :tenant, :run, last_seq, :key, :component, :type, :summary FROM next"
        ),
        {
            "tenant": tenant_id,
            "run": run_id,
            "key": effect_key,
            "component": component,
            "type": type_,
            "summary": summary,
        },
    )
    return True


async def insert_run(
    connection: AsyncConnection,
    actor: Actor,
    incident_id: UUID,
    kind: str,
    settings: RunSettings,
    request_id: str,
) -> UUID:
    """Create the run, its job and its first event in the caller's transaction."""
    incident = await get_incident(connection, incident_id)
    if kind != "queue_diagnostic" and incident["snapshot_id"] is None:
        raise ConflictError("no_dataset", "This incident has no dataset to collect evidence from.")
    run_id: UUID | None = await connection.scalar(
        text(
            "INSERT INTO opsmind.runs (tenant_id, incident_id, kind, profile, memory, "
            "search_mode, rerank, request_id, requested_by) VALUES (:tenant, :incident, :kind, "
            ":profile, :memory, :search_mode, :rerank, :request, :user) "
            "ON CONFLICT (incident_id) "
            "WHERE status IN ('queued', 'running', 'waiting_approval') DO NOTHING RETURNING id"
        ),
        {
            "tenant": actor.tenant_id,
            "incident": incident_id,
            "kind": kind,
            **settings.model_dump(include=set(RunSettings.model_fields)),
            "request": request_id,
            "user": actor.user_id,
        },
    )
    if run_id is None:
        raise ConflictError("run_active", "This incident already has an active run.")
    await connection.execute(
        text("INSERT INTO opsmind.jobs (tenant_id, run_id) VALUES (:tenant, :run)"),
        {"tenant": actor.tenant_id, "run": run_id},
    )
    await append_event(
        connection, actor.tenant_id, run_id, "queued", "api", "run_queued", "Waiting for a worker."
    )
    return run_id


async def cancel_run(connection: AsyncConnection, actor: Actor, run_id: UUID) -> None:
    """Cancel a waiting run now, or ask the worker to stop a running one."""
    await get_run(connection, run_id)
    job_status = await connection.scalar(
        text("SELECT status FROM opsmind.jobs WHERE run_id = :run FOR UPDATE"), {"run": run_id}
    )
    if job_status in {"queued", "waiting"}:
        await connection.execute(
            text("UPDATE opsmind.jobs SET status = 'cancelled' WHERE run_id = :run"),
            {"run": run_id},
        )
        await connection.execute(
            text(
                "UPDATE opsmind.runs SET status = :status, stop_reason = 'cancelled_by_user', "
                "finished_at = now() WHERE id = :run"
            ),
            {"run": run_id, "status": RunStatus.CANCELLED.value},
        )
        await append_event(
            connection, actor.tenant_id, run_id, "finished", "api", "run_cancelled", "Cancelled."
        )
    elif job_status == "running":
        await connection.execute(
            text("UPDATE opsmind.jobs SET cancel_requested = true WHERE run_id = :run"),
            {"run": run_id},
        )
        await append_event(
            connection,
            actor.tenant_id,
            run_id,
            "cancel_requested",
            "api",
            "cancel_requested",
            "Cancellation requested. The worker stops after its current step.",
        )
    else:
        raise ConflictError("run_finished", "This run has already finished.")
