"""What a job is allowed to do while it runs."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncConnection

from opsmind.domain.runs import RunStatus
from opsmind.persistence.jobs import ClaimedJob, JobQueue


class Stopping(Exception):
    """The worker was asked to shut down."""


class Cancelled(Exception):
    """The user asked to stop this run."""


async def _nothing(_: AsyncConnection) -> None:
    return None


@dataclass(frozen=True)
class StepResult:
    """`save` runs in the same transaction as the event, so both are kept or neither."""

    summary: str
    save: Callable[[AsyncConnection], Awaitable[None]] = _nothing


@dataclass(frozen=True)
class Outcome:
    """How the run ended, as far as the job is concerned."""

    status: RunStatus = RunStatus.COMPLETED
    summary: str = "Finished."
    reason: str | None = None
    wake_at: datetime | None = None  # set when the run waits for a person


class JobContext:
    """What a job may do: record steps, and learn when it has to stop."""

    def __init__(
        self, queue: JobQueue, job: ClaimedJob, done: set[str], stop: asyncio.Event
    ) -> None:
        self.queue = queue
        self.job = job
        self.done = done
        self._stop = stop

    async def check(self) -> None:
        """Raise if the run should not continue. Called before anything slow or costly."""
        if self._stop.is_set():
            raise Stopping
        if await self.queue.cancel_requested(self.job):
            raise Cancelled

    async def step(
        self, key: str, component: str, work: Callable[[], Awaitable[StepResult]]
    ) -> None:
        """Run a step unless an earlier attempt finished it, then save its summary."""
        if key in self.done:
            return
        await self.check()
        result = await work()
        if await self.queue.record(
            self.job, key, component, "step_completed", result.summary[:500], result.save
        ):
            raise Cancelled


Handler = Callable[[JobContext], Awaitable[Outcome]]
