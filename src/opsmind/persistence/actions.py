"""Proposals, decisions and simulated changes."""

import json
from datetime import timedelta
from uuid import UUID, uuid5

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from opsmind.adapters.simulated_change import METRICS, after_change
from opsmind.domain.access import Actor
from opsmind.domain.actions import ActionRecord, ProposalBody, judge
from opsmind.domain.errors import ConflictError, NotFoundError
from opsmind.domain.investigation import Decided, Measured
from opsmind.persistence.evidence import RunScope
from opsmind.persistence.jobs import ClaimedJob
from opsmind.workflows.policy import baseline_of

APPROVAL_TIME = timedelta(hours=1)

RECORD = (
    "SELECT p.id, p.run_id, r.incident_id, i.title AS incident, p.version, p.digest, "
    "p.body AS proposal, p.created_at, p.expires_at, p.expires_at <= now() AS expired, "
    "r.status = 'waiting_approval' AS waiting, d.decision, d.comment, d.decided_at, "
    "c.outcome, c.reason, c.measured, r.recovery, p.requested_by::text AS requested_by, "
    "d.decided_by::text AS decided_by "
    "FROM opsmind.proposals p JOIN opsmind.runs r ON r.id = p.run_id "
    "JOIN opsmind.incidents i ON i.id = r.incident_id "
    "LEFT JOIN opsmind.decisions d ON d.proposal_id = p.id "
    "LEFT JOIN opsmind.receipts c ON c.proposal_id = p.id "
)


# The API may read accounts and shows addresses. The worker may not, and sees only IDs.
NAMED = RECORD.replace("p.requested_by::text", "asker.email").replace(
    "d.decided_by::text", "decider.email"
) + (
    "JOIN opsmind.users asker ON asker.id = p.requested_by "
    "LEFT JOIN opsmind.users decider ON decider.id = d.decided_by "
)


async def for_run(connection: AsyncConnection, run_id: UUID) -> ActionRecord | None:
    rows = await connection.execute(text(RECORD + "WHERE p.run_id = :run"), {"run": run_id})
    row = rows.mappings().one_or_none()
    return ActionRecord.from_row(row) if row else None


async def find(connection: AsyncConnection, run_id: UUID) -> ActionRecord | None:
    """Like `for_run`, with addresses."""
    rows = await connection.execute(text(NAMED + "WHERE p.run_id = :run"), {"run": run_id})
    row = rows.mappings().one_or_none()
    return ActionRecord.from_row(row) if row else None


async def get(connection: AsyncConnection, proposal_id: UUID) -> ActionRecord:
    rows = await connection.execute(text(NAMED + "WHERE p.id = :id"), {"id": proposal_id})
    row = rows.mappings().one_or_none()
    if row is None:
        raise NotFoundError("Proposal not found.")
    return ActionRecord.from_row(row)


async def list_recent(connection: AsyncConnection) -> list[ActionRecord]:
    """Waiting proposals first, then the newest."""
    rows = await connection.execute(
        text(NAMED + "ORDER BY (r.status = 'waiting_approval') DESC, p.created_at DESC LIMIT 50")
    )
    return [ActionRecord.from_row(row) for row in rows.mappings()]


def proposal_id_of(run_id: UUID) -> UUID:
    return uuid5(run_id, "proposal")


async def save_proposal(connection: AsyncConnection, job: ClaimedJob, body: ProposalBody) -> None:
    await connection.execute(
        text(
            "INSERT INTO opsmind.proposals (id, tenant_id, run_id, digest, body, requested_by, "
            "expires_at) SELECT :id, :tenant, r.id, :digest, CAST(:body AS jsonb), "
            "r.requested_by, now() + :time FROM opsmind.runs r WHERE r.id = :run "
            "ON CONFLICT (run_id) DO NOTHING"
        ),
        {
            "id": proposal_id_of(job.run_id),
            "tenant": job.tenant_id,
            "run": job.run_id,
            "digest": body.digest,
            "body": body.model_dump_json(),
            "time": APPROVAL_TIME,
        },
    )


async def decide(
    connection: AsyncConnection,
    actor: Actor,
    proposal_id: UUID,
    decision: Decided,
    version: int,
    digest: str,
    comment: str,
) -> None:
    """Record one decision and wake the run. The caller has checked the approver role."""
    run_id = await connection.scalar(
        text("SELECT run_id FROM opsmind.proposals WHERE id = :id"), {"id": proposal_id}
    )
    if run_id is None:
        raise NotFoundError("Proposal not found.")
    # Two decisions at the same moment take turns here.
    await connection.execute(
        text("SELECT 1 FROM opsmind.jobs WHERE run_id = :run FOR UPDATE"), {"run": run_id}
    )
    record = await get(connection, proposal_id)
    if record.requested_by == actor.email:
        raise ConflictError(
            "self_approval", "Someone else has to decide, because you started this investigation."
        )
    if record.decision is not None:
        raise ConflictError("already_decided", f"This proposal was already {record.decision}.")
    if record.expired or not record.waiting:
        raise ConflictError("not_waiting", "This proposal has expired or was cancelled.")
    if (version, digest) != (record.version, record.digest):
        raise ConflictError("stale_proposal", "The proposal has changed. Read it again.")
    await connection.execute(
        text(
            "INSERT INTO opsmind.decisions "
            "(proposal_id, tenant_id, decision, digest, comment, decided_by) "
            "VALUES (:id, :tenant, :decision, :digest, :comment, :user)"
        ),
        {
            "id": proposal_id,
            "tenant": actor.tenant_id,
            "decision": decision,
            "digest": digest,
            "comment": comment,
            "user": actor.user_id,
        },
    )
    await connection.execute(
        text(
            "UPDATE opsmind.jobs SET status = 'queued' WHERE run_id = :run AND status = 'waiting'"
        ),
        {"run": run_id},
    )


async def carry_out(connection: AsyncConnection, job: ClaimedJob) -> None:
    """Apply an approved proposal, or record why not. Safe to repeat: one receipt per proposal.

    Everything is read again from the database, because time has passed since the decision.
    """
    record = await for_run(connection, job.run_id)
    if record is None or record.outcome is not None:
        return
    reason = await _refusal(connection, job, record)
    if reason is None:
        added = await connection.scalar(
            text(
                "INSERT INTO opsmind.overlays "
                "(proposal_id, tenant_id, incident_id, service, setting, value) VALUES "
                "(:id, :tenant, :incident, :service, :setting, :value) "
                "ON CONFLICT DO NOTHING RETURNING proposal_id"
            ),
            {
                "id": record.id,
                "tenant": job.tenant_id,
                "incident": record.incident_id,
                "service": record.proposal.service,
                "setting": record.proposal.setting,
                "value": record.proposal.new_value,
            },
        )
        if added is None:
            reason = "The setting no longer has the value it had when this was proposed."
    await connection.execute(
        text(
            "INSERT INTO opsmind.receipts (proposal_id, tenant_id, outcome, reason) "
            "VALUES (:id, :tenant, :outcome, :reason)"
        ),
        {
            "id": record.id,
            "tenant": job.tenant_id,
            "outcome": "not_applied" if reason else "applied",
            "reason": reason or "Approved and applied to the simulation only.",
        },
    )


async def _refusal(
    connection: AsyncConnection, job: ClaimedJob, record: ActionRecord
) -> str | None:
    if record.decision is None:
        return "Nobody decided before it expired."
    if record.decision == "rejected":
        return "It was rejected."
    if record.expired:
        return "It expired before it could be applied."
    row = (
        await connection.execute(
            text(
                "SELECT digest, opsmind.may_approve(:tenant, decided_by) AS allowed "
                "FROM opsmind.decisions WHERE proposal_id = :id"
            ),
            {"tenant": job.tenant_id, "id": record.id},
        )
    ).one()
    if row.digest != record.digest or record.proposal.digest != record.digest:
        return "The proposal does not match what was approved."
    if not row.allowed:
        return "The person who approved it no longer may."
    return None


async def measure(connection: AsyncConnection, job: ClaimedJob, scope: RunScope) -> None:
    """Observe the simulated service after the change and judge the result from the numbers."""
    record = await for_run(connection, job.run_id)
    if record is None or record.outcome != "applied" or record.measured is not None:
        return
    baseline = baseline_of(scope.window)
    rows = await connection.execute(
        text(
            "SELECT metric, percentile_cont(0.5) WITHIN GROUP (ORDER BY value) "
            "FILTER (WHERE at >= :b0 AND at < :b1) AS before, percentile_cont(0.5) WITHIN GROUP "
            "(ORDER BY value) FILTER (WHERE at >= :i0 AND at < :i1) AS during "
            "FROM opsmind.snapshot_metrics WHERE snapshot_id = :snapshot AND service = :service "
            "AND metric = ANY(:metrics) GROUP BY metric"
        ),
        {
            "b0": baseline.start,
            "b1": baseline.end,
            "i0": scope.window.start,
            "i1": scope.window.end,
            "snapshot": scope.snapshot_id,
            "service": record.proposal.service,
            "metrics": [*METRICS, "db_pool_in_use"],
        },
    )
    found = {row.metric: row for row in rows if row.before is not None and row.during is not None}
    measured: list[Measured] = []
    if found.keys() >= {*METRICS, "db_pool_in_use"}:
        after = after_change(
            {name: found[name].before for name in METRICS},
            {name: found[name].during for name in METRICS},
            needed=found["db_pool_in_use"].before,
            limit=int(record.proposal.new_value),
            seed=record.id,
        )
        measured = [
            Measured(
                metric=name,
                unit=unit,
                before=round(found[name].before, 2),
                during=round(found[name].during, 2),
                after=after[name],
            )
            for name, unit in METRICS.items()
        ]
    await connection.execute(
        text(
            "UPDATE opsmind.receipts SET measured = CAST(:measured AS jsonb) "
            "WHERE proposal_id = :id"
        ),
        {"id": record.id, "measured": json.dumps([item.model_dump() for item in measured])},
    )
    await connection.execute(
        text("UPDATE opsmind.runs SET recovery = :recovery WHERE id = :run"),
        {"run": job.run_id, "recovery": judge(measured)},
    )
