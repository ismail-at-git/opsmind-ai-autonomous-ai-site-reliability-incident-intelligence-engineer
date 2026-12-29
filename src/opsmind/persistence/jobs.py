"""The job queue as the worker sees it."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from opsmind.domain.errors import LeaseLostError
from opsmind.domain.runs import RunStatus, sources_of
from opsmind.persistence.database import Database
from opsmind.persistence.incidents import append_event


@dataclass(frozen=True)
class ClaimedJob:
    job_id: UUID
    tenant_id: UUID
    run_id: UUID
    token: int
    attempt: int


class JobQueue:
    def __init__(self, database: Database, worker: str, lease_seconds: int = 30) -> None:
        self.database = database
        self.worker = worker
        self.lease_seconds = lease_seconds

    async def claim(self) -> ClaimedJob | None:
        """Take one job in a short transaction. No lock is held while the job runs."""
        async with self.database.identity() as connection:
            row = (
                await connection.execute(
                    text("SELECT * FROM opsmind.claim_job(:worker, :lease)"),
                    {"worker": self.worker, "lease": self.lease_seconds},
                )
            ).one_or_none()
        if row is None:
            return None
        return ClaimedJob(row.o_job, row.o_tenant, row.o_run, row.o_token, row.o_attempt)

    async def _own(self, connection: AsyncConnection, job: ClaimedJob) -> bool:
        """Lock the job if it is still ours. Returns whether cancellation was requested."""
        row = (
            await connection.execute(
                text(
                    "SELECT cancel_requested FROM opsmind.jobs WHERE id = :id AND "
                    "fencing_token = :token AND status = 'running' AND lease_until > now() "
                    "FOR UPDATE"
                ),
                {"id": job.job_id, "token": job.token},
            )
        ).one_or_none()
        if row is None:
            raise LeaseLostError
        return bool(row.cancel_requested)

    async def heartbeat(self, job: ClaimedJob) -> None:
        async with self.database.tenant(job.tenant_id) as connection:
            await self._own(connection, job)
            await connection.execute(
                text(
                    "UPDATE opsmind.jobs SET lease_until = now() + make_interval(secs => :lease) "
                    "WHERE id = :id"
                ),
                {"id": job.job_id, "lease": self.lease_seconds},
            )

    async def start(self, job: ClaimedJob) -> tuple[str, set[str]]:
        """Mark the run as running. Returns its kind and the effects earlier attempts recorded."""
        async with self.database.tenant(job.tenant_id) as connection:
            await self._own(connection, job)
            waited = await connection.scalar(
                text("SELECT status = 'waiting_approval' FROM opsmind.runs WHERE id = :run"),
                {"run": job.run_id},
            )
            await connection.execute(
                text(
                    "UPDATE opsmind.runs SET status = 'running', "
                    "started_at = coalesce(started_at, now()) "
                    "WHERE id = :run AND status = ANY(:sources)"
                ),
                {"run": job.run_id, "sources": sources_of(RunStatus.RUNNING)},
            )
            summary = "A worker started this run."
            if waited:
                summary = "A worker continued this run after the wait for a decision."
            elif job.attempt > 1:
                summary = f"A worker resumed this run (attempt {job.attempt})."
            await append_event(
                connection,
                job.tenant_id,
                job.run_id,
                f"started:{job.token}",
                "worker",
                "run_started",
                summary,
            )
            keys = await connection.scalars(
                text("SELECT effect_key FROM opsmind.run_events WHERE run_id = :run"),
                {"run": job.run_id},
            )
            done = set(keys)
            kind = await connection.scalar(
                text("SELECT kind FROM opsmind.runs WHERE id = :run"), {"run": job.run_id}
            )
        return str(kind), done

    async def record(
        self,
        job: ClaimedJob,
        effect_key: str,
        component: str,
        type_: str,
        summary: str,
        save: Callable[[AsyncConnection], Awaitable[None]] | None = None,
    ) -> bool:
        """Save a finished step. Returns whether cancellation was requested."""
        async with self.database.tenant(job.tenant_id) as connection:
            cancelled = await self._own(connection, job)
            new = await append_event(
                connection, job.tenant_id, job.run_id, effect_key, component, type_, summary
            )
            if new and save is not None:
                await save(connection)
        return cancelled

    async def save(
        self, job: ClaimedJob, action: Callable[[AsyncConnection], Awaitable[None]]
    ) -> None:
        """Write something that is not an event, unless another worker has taken over."""
        async with self.database.tenant(job.tenant_id) as connection:
            await self._own(connection, job)
            await action(connection)

    async def cancel_requested(self, job: ClaimedJob) -> bool:
        async with self.database.tenant(job.tenant_id) as connection:
            return await self._own(connection, job)

    async def finish(
        self, job: ClaimedJob, status: RunStatus, summary: str, reason: str | None = None
    ) -> None:
        job_status = {RunStatus.FAILED: "failed", RunStatus.CANCELLED: "cancelled"}
        async with self.database.tenant(job.tenant_id) as connection:
            await self._own(connection, job)
            changed: Any = await connection.execute(
                text(
                    "UPDATE opsmind.runs SET status = :status, stop_reason = :reason, "
                    "finished_at = now() WHERE id = :run AND status = ANY(:sources)"
                ),
                {
                    "status": status.value,
                    "reason": reason,
                    "run": job.run_id,
                    "sources": sources_of(status),
                },
            )
            if changed.rowcount != 1:
                raise RuntimeError(f"run cannot move to {status}")
            await connection.execute(
                text("UPDATE opsmind.jobs SET status = :status, lease_until = NULL WHERE id = :id"),
                {"status": job_status.get(status, "done"), "id": job.job_id},
            )
            await append_event(
                connection,
                job.tenant_id,
                job.run_id,
                "finished",
                "worker",
                f"run_{status.value}",
                summary,
            )

    async def pause(self, job: ClaimedJob, wake_at: datetime, summary: str) -> bool:
        """Wait for a person without a worker. Returns whether cancellation was requested instead.

        The attempts start again at zero, because waiting is not a failure.
        """
        async with self.database.tenant(job.tenant_id) as connection:
            if await self._own(connection, job):
                return True
            await connection.execute(
                text(
                    "UPDATE opsmind.runs SET status = 'waiting_approval' "
                    "WHERE id = :run AND status = 'running'"
                ),
                {"run": job.run_id},
            )
            await connection.execute(
                text(
                    "UPDATE opsmind.jobs SET status = 'waiting', lease_until = NULL, "
                    "wake_at = :wake, attempts = 0 WHERE id = :id"
                ),
                {"id": job.job_id, "wake": wake_at},
            )
            await append_event(
                connection,
                job.tenant_id,
                job.run_id,
                "waiting",
                "worker",
                "approval_needed",
                summary,
            )
        return False

    async def release(self, job: ClaimedJob) -> None:
        """Give the job back during a planned shutdown, without using up an attempt."""
        async with self.database.tenant(job.tenant_id) as connection:
            await self._own(connection, job)
            await connection.execute(
                text(
                    "UPDATE opsmind.jobs SET status = 'queued', lease_until = NULL, "
                    "attempts = attempts - 1 WHERE id = :id"
                ),
                {"id": job.job_id},
            )
