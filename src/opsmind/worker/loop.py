"""Claims jobs one at a time and keeps the lease alive while each one runs."""

import asyncio
import logging
import time
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from opsmind.domain.errors import LeaseLostError
from opsmind.domain.runs import RunStatus
from opsmind.logs import run_context
from opsmind.models.gateway import ModelGateway
from opsmind.persistence.jobs import ClaimedJob, JobQueue
from opsmind.worker.collection import evidence_collection
from opsmind.worker.context import (
    Cancelled,
    Handler,
    JobContext,
    Outcome,
    StepResult,
    Stopping,
)
from opsmind.workflows.run import investigation

logger = logging.getLogger(__name__)

IDLE_SECONDS = 1.0


async def queue_diagnostic(context: JobContext) -> Outcome:
    """Proves that the queue works. It is not an investigation and uses no AI."""
    queue, job = context.queue, context.job

    async def read_incident() -> StepResult:
        async with queue.database.tenant(job.tenant_id) as connection:
            service = await connection.scalar(
                text(
                    "SELECT s.name FROM opsmind.runs r JOIN opsmind.incidents i "
                    "ON i.id = r.incident_id JOIN opsmind.services s ON s.id = i.service_id "
                    "WHERE r.id = :run"
                ),
                {"run": job.run_id},
            )
        return StepResult(f"Read the incident for service {service}.")

    async def wait() -> StepResult:
        await asyncio.sleep(1)
        return StepResult("Held the job for one second while its lease stayed active.")

    await context.step("read_incident", "diagnostic", read_incident)
    for number in range(1, 4):
        await context.step(f"wait_{number}", "diagnostic", wait)
    return Outcome()


def handlers(
    reader_url: str, models: Path | None = None, gateway: ModelGateway | None = None
) -> dict[str, Handler]:
    return {
        "queue_diagnostic": queue_diagnostic,
        "evidence_collection": evidence_collection(reader_url, models),
        "investigation": investigation(reader_url, models, gateway or ModelGateway(None)),
    }


async def _keep_lease(queue: JobQueue, job: ClaimedJob) -> None:
    while True:
        await asyncio.sleep(queue.lease_seconds / 3)
        await queue.heartbeat(job)


async def run_job(
    queue: JobQueue, job: ClaimedJob, stop: asyncio.Event, available: dict[str, Handler]
) -> None:
    run_context.set(str(job.run_id))
    kind, done = await queue.start(job)
    work = asyncio.ensure_future(available[kind](JobContext(queue, job, done, stop)))
    lease = asyncio.create_task(_keep_lease(queue, job))
    try:
        # If the lease is lost, stop working at once instead of at the next step.
        await asyncio.wait({work, lease}, return_when=asyncio.FIRST_COMPLETED)
        if not work.done():
            await lease  # raises the reason
        outcome = await work
        if outcome.wake_at is None:
            await queue.finish(job, outcome.status, outcome.summary, outcome.reason)
        elif await queue.pause(job, outcome.wake_at, outcome.summary):
            raise Cancelled
    except Cancelled:
        await queue.finish(job, RunStatus.CANCELLED, "Cancelled.", "cancelled_by_user")
    except Stopping:
        await queue.release(job)
    except (LeaseLostError, SQLAlchemyError, OSError):
        raise  # the lease expires and another attempt resumes from the last saved step
    except Exception:
        logger.exception("job failed")
        await queue.finish(job, RunStatus.FAILED, "Stopped by an internal error.", "internal_error")
    finally:
        for task in (work, lease):
            task.cancel()
        await asyncio.gather(work, lease, return_exceptions=True)


async def run_worker(queue: JobQueue, stop: asyncio.Event, available: dict[str, Handler]) -> None:
    logger.info("worker %s is ready", queue.worker)
    while not stop.is_set():
        try:
            job = await queue.claim()
            if job is not None:
                started = time.monotonic()
                try:
                    await run_job(queue, job, stop, available)
                finally:
                    seconds = round(time.monotonic() - started, 1)
                    fields = {"attempt": job.attempt, "duration_s": seconds}
                    logger.info("job ended", extra={"fields": fields})
                    run_context.set(None)
                continue
        except LeaseLostError:
            logger.warning("lost the lease; another worker will continue the run")
        except (SQLAlchemyError, OSError) as error:
            logger.warning("database problem: %s", type(error).__name__)
        try:
            await asyncio.wait_for(stop.wait(), IDLE_SECONDS)
        except TimeoutError:
            pass
