"""Snapshots as the application sees them, tool capabilities and the evidence ledger."""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid5

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection

from opsmind.domain import evidence as e
from opsmind.domain.errors import NotFoundError
from opsmind.persistence.incidents import get_run
from opsmind.persistence.jobs import ClaimedJob

CAPABILITY_LIFETIME = timedelta(minutes=15)


@dataclass(frozen=True)
class RunScope:
    snapshot_id: UUID
    service: str
    services: list[str]
    window: e.Window


async def list_datasets(connection: AsyncConnection) -> list[RowMapping]:
    rows = await connection.execute(
        text(
            "SELECT p.id, p.code, p.version, s.id AS service_id, p.service, p.reported_symptoms, "
            "p.window_start, p.window_end FROM opsmind.snapshots p "
            "JOIN opsmind.services s ON s.name = p.service ORDER BY p.code, p.version"
        )
    )
    return list(rows.mappings())


async def run_scope(connection: AsyncConnection, run_id: UUID) -> RunScope | None:
    """What a run may look at. None if its incident has no dataset."""
    row = (
        await connection.execute(
            text(
                "SELECT p.id, p.topology, s.name AS service, i.window_start, i.window_end "
                "FROM opsmind.runs r JOIN opsmind.incidents i ON i.id = r.incident_id "
                "JOIN opsmind.services s ON s.id = i.service_id "
                "JOIN opsmind.snapshots p ON p.id = i.snapshot_id WHERE r.id = :run"
            ),
            {"run": run_id},
        )
    ).one_or_none()
    if row is None:
        return None
    return RunScope(
        snapshot_id=row.id,
        service=row.service,
        services=sorted(row.topology),
        window=e.Window(start=row.window_start, end=row.window_end),
    )


async def guidance_query(connection: AsyncConnection, run_id: UUID) -> str:
    """The reported symptoms and the error codes found so far, as search words."""
    row = (
        await connection.execute(
            text(
                "SELECT i.title || '. ' || i.description AS words, ARRAY(SELECT DISTINCT "
                "g ->> 'error_code' FROM opsmind.evidence v, "
                "jsonb_array_elements(v.result #> '{data,groups}') g WHERE v.run_id = r.id "
                "AND v.tool = 'summarize_logs' AND g ->> 'level' = 'ERROR' "
                "AND g ->> 'error_code' IS NOT NULL ORDER BY 1 LIMIT 3) AS codes "
                "FROM opsmind.runs r JOIN opsmind.incidents i ON i.id = r.incident_id "
                "WHERE r.id = :run"
            ),
            {"run": run_id},
        )
    ).one()
    codes = " ".join(row.codes)
    return f"{codes} {row.words}".strip()[:400]


async def grant_capability(
    connection: AsyncConnection, job: ClaimedJob, scope: RunScope, token_hash: bytes
) -> None:
    """Replace any capability an earlier attempt left behind."""
    await revoke_capabilities(connection, job.run_id)
    await connection.execute(
        text(
            "INSERT INTO opsmind.capabilities "
            "(token_hash, tenant_id, run_id, snapshot_id, services, expires_at) "
            "VALUES (:hash, :tenant, :run, :snapshot, :services, now() + :lifetime)"
        ),
        {
            "hash": token_hash,
            "tenant": job.tenant_id,
            "run": job.run_id,
            "snapshot": scope.snapshot_id,
            "services": scope.services,
            "lifetime": CAPABILITY_LIFETIME,
        },
    )


async def revoke_capabilities(connection: AsyncConnection, run_id: UUID) -> None:
    await connection.execute(
        text("DELETE FROM opsmind.capabilities WHERE run_id = :run"), {"run": run_id}
    )


@dataclass(frozen=True)
class Collected:
    tool: str
    request: e.Request
    result: e.ToolResult
    duration_ms: int


def evidence_id(run_id: UUID, tool: str, request: e.Request) -> UUID:
    """The same question in the same run always has the same ID."""
    return uuid5(run_id, f"{tool}:{json.dumps(e.normalized(request), sort_keys=True)}")


async def save_evidence(
    connection: AsyncConnection, job: ClaimedJob, scope: RunScope, item: Collected
) -> None:
    result = item.result.model_dump_json()
    await connection.execute(
        text(
            "INSERT INTO opsmind.evidence (id, tenant_id, run_id, snapshot_id, number, class, "
            "tool, request, status, result, fingerprint, duration_ms) SELECT :id, :tenant, :run, "
            ":snapshot, coalesce(max(number), 0) + 1, :class, :tool, CAST(:request AS jsonb), "
            ":status, CAST(:result AS jsonb), :fingerprint, :duration "
            "FROM opsmind.evidence WHERE run_id = :run ON CONFLICT (id) DO NOTHING"
        ),
        {
            "id": evidence_id(job.run_id, item.tool, item.request),
            "tenant": job.tenant_id,
            "run": job.run_id,
            "snapshot": scope.snapshot_id,
            "class": e.evidence_class(item.tool).value,
            "tool": item.tool,
            "request": json.dumps(e.normalized(item.request)),
            "status": item.result.status.value,
            "result": result,
            "fingerprint": hashlib.sha256(result.encode()).hexdigest(),
            "duration": item.duration_ms,
        },
    )


EVIDENCE = (
    "SELECT v.id, v.run_id, v.number, v.class, v.tool, v.request, v.status, v.result, "
    "v.fingerprint, v.duration_ms, v.collected_at, p.code || ' v' || p.version AS dataset "
    "FROM opsmind.evidence v JOIN opsmind.snapshots p ON p.id = v.snapshot_id "
)


async def list_evidence(connection: AsyncConnection, run_id: UUID) -> list[RowMapping]:
    await get_run(connection, run_id)
    rows = await connection.execute(
        text(EVIDENCE + "WHERE v.run_id = :run ORDER BY v.number LIMIT 100"), {"run": run_id}
    )
    return list(rows.mappings())


async def get_evidence(connection: AsyncConnection, evidence_id: UUID) -> RowMapping:
    row = (
        (await connection.execute(text(EVIDENCE + "WHERE v.id = :id"), {"id": evidence_id}))
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise NotFoundError("Evidence not found.")
    return row


async def dataset_matches(
    connection: AsyncConnection, snapshot_id: UUID, service_id: UUID, start: datetime, end: datetime
) -> bool:
    """Whether the dataset has this service and any data in the window."""
    found = await connection.scalar(
        text(
            "SELECT p.topology ? s.name AND :start < p.clock "
            "AND :end > p.clock - interval '3 hours' "
            "FROM opsmind.snapshots p, opsmind.services s "
            "WHERE p.id = :snapshot AND s.id = :service"
        ),
        {"snapshot": snapshot_id, "service": service_id, "start": start, "end": end},
    )
    return bool(found)
