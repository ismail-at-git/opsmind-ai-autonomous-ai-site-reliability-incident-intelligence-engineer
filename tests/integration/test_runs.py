import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pytest

from conftest import MigratedDatabase, NewPerson, Person, sql
from opsmind.domain.errors import LeaseLostError
from opsmind.persistence.database import Database
from opsmind.persistence.jobs import ClaimedJob, JobQueue
from opsmind.persistence.readiness import create_runtime_engine
from opsmind.worker import loop

HANDLERS = loop.handlers("unused")


@pytest.fixture(autouse=True)
def _empty_queue(database: MigratedDatabase) -> None:
    """Runs left by other tests must not be picked up here."""
    sql(database, "UPDATE opsmind.jobs SET status = 'cancelled' WHERE status <> 'done'")
    sql(
        database,
        "UPDATE opsmind.runs SET status = 'cancelled' WHERE status IN ('queued', 'running')",
    )


def with_queue[T](database: MigratedDatabase, action: Callable[[JobQueue], Awaitable[T]]) -> T:
    async def run() -> T:
        engine = create_runtime_engine(database.worker_url)
        try:
            return await action(JobQueue(Database(engine), "test-worker"))
        finally:
            await engine.dispose()

    return asyncio.run(run())


async def claimed(queue: JobQueue) -> ClaimedJob:
    job = await queue.claim()
    assert job is not None
    return job


def events(person: Person, run: str, after: int = 0) -> list[dict[str, str]]:
    result: list[dict[str, str]] = person.get(f"/runs/{run}/events?after_seq={after}").json()
    return result


def test_resubmitting_does_not_duplicate_work(new_person: NewPerson) -> None:
    person = new_person()
    first = person.post("/incidents", person.incident(), key="same-key-1")
    again = person.post("/incidents", person.incident(), key="same-key-1")
    changed = person.post("/incidents", person.incident(title="Other"), key="same-key-1")

    assert (first.status_code, again.status_code, changed.status_code) == (201, 200, 409)
    assert first.json()["id"] == again.json()["id"]
    assert changed.json()["error"]["code"] == "idempotency_conflict"
    assert len(person.get("/incidents").json()["items"]) == 1


def test_simultaneous_submits_create_one_incident(new_person: NewPerson) -> None:
    person = new_person()
    with ThreadPoolExecutor(5) as pool:
        answers = list(
            pool.map(lambda _: person.post("/incidents", person.incident(), key="k" * 10), range(5))
        )

    assert sorted(answer.status_code for answer in answers) == [200, 200, 200, 200, 201]
    assert len({answer.json()["id"] for answer in answers}) == 1


def test_invalid_input_is_named_but_not_repeated(new_person: NewPerson) -> None:
    person = new_person()
    response = person.post(
        "/incidents",
        person.incident(reported_severity="hunter2", window_start="2026-01-01T10:00:00"),
    )

    assert response.status_code == 422
    assert "hunter2" not in response.text
    assert len(response.json()["error"]["fields"]) == 2


def test_pages_cover_everything_once(new_person: NewPerson) -> None:
    person = new_person()
    created = [
        person.post("/incidents", person.incident(title=f"i{n}")).json()["id"] for n in range(5)
    ]
    seen: list[str] = []
    cursor = ""
    while True:
        page = person.get(f"/incidents?limit=2{cursor}").json()
        seen += [item["id"] for item in page["items"]]
        if page["next_cursor"] is None:
            break
        cursor = f"&cursor={page['next_cursor']}"

    assert seen == created[::-1]


def test_a_run_completes_and_events_are_ordered(
    new_person: NewPerson, database: MigratedDatabase
) -> None:
    person = new_person()
    run = person.new_run()
    incident = person.get(f"/runs/{run}").json()["incident_id"]
    second = person.post(f"/incidents/{incident}/runs", {"kind": "queue_diagnostic"})
    assert second.json()["error"]["code"] == "run_active"

    async def work(queue: JobQueue) -> None:
        await loop.run_job(queue, await claimed(queue), asyncio.Event(), HANDLERS)

    with_queue(database, work)

    assert person.get(f"/runs/{run}").json()["status"] == "completed"
    found = events(person, run)
    assert [event["seq"] for event in found] == list(range(1, 8))
    assert found[0]["type"] == "run_queued"
    assert found[-1]["type"] == "run_completed"
    assert events(person, run, after=5) == found[5:]
    assert person.post(f"/runs/{run}/cancel").json()["error"]["code"] == "run_finished"


def test_a_crashed_worker_is_replaced_and_cannot_write_later(
    new_person: NewPerson, database: MigratedDatabase
) -> None:
    person = new_person()
    run = person.new_run()

    async def scenario(queue: JobQueue) -> None:
        crashed = await claimed(queue)
        await queue.start(crashed)
        await queue.record(crashed, "read_incident", "diagnostic", "step_completed", "Read.")
        assert await queue.claim() is None  # the lease still protects the job
        await asyncio.to_thread(
            sql,
            database,
            "UPDATE opsmind.jobs SET lease_until = now() - interval '1 second' "
            "WHERE status = 'running'",
        )
        replacement = await claimed(queue)
        assert (replacement.job_id, replacement.attempt) == (crashed.job_id, 2)
        with pytest.raises(LeaseLostError):
            await queue.record(crashed, "late", "diagnostic", "step_completed", "Too late.")
        with pytest.raises(LeaseLostError):
            await queue.heartbeat(crashed)
        await loop.run_job(queue, replacement, asyncio.Event(), HANDLERS)

    with_queue(database, scenario)

    summaries = [event["summary"] for event in events(person, run)]
    assert person.get(f"/runs/{run}").json()["status"] == "completed"
    assert summaries.count("Read.") == 1
    assert not any("Read the incident" in summary for summary in summaries)  # not repeated
    assert "A worker resumed this run (attempt 2)." in summaries
    assert "Too late." not in summaries


def test_a_job_that_keeps_killing_workers_is_stopped(
    new_person: NewPerson, database: MigratedDatabase
) -> None:
    person = new_person()
    run = person.new_run()

    async def scenario(queue: JobQueue) -> None:
        for _ in range(3):
            await claimed(queue)
            await asyncio.to_thread(
                sql,
                database,
                "UPDATE opsmind.jobs SET lease_until = now() - interval '1 second' "
                "WHERE status = 'running'",
            )
        assert await queue.claim() is None

    with_queue(database, scenario)

    result = person.get(f"/runs/{run}").json()
    assert (result["status"], result["stop_reason"]) == ("failed", "attempts_exhausted")
    assert events(person, run)[-1]["type"] == "run_failed"


def test_cancelling(new_person: NewPerson, database: MigratedDatabase) -> None:
    person = new_person()
    waiting = person.new_run()
    assert person.post(f"/runs/{waiting}/cancel").json()["status"] == "cancelled"

    running = person.new_run()

    async def scenario(queue: JobQueue) -> None:
        job = await claimed(queue)
        assert job.run_id == UUID(running)  # the cancelled one was not offered
        answer = await asyncio.to_thread(person.post, f"/runs/{running}/cancel")
        assert answer.json()["cancel_requested"] is True
        await loop.run_job(queue, job, asyncio.Event(), HANDLERS)

    with_queue(database, scenario)

    assert person.get(f"/runs/{running}").json()["status"] == "cancelled"


def test_planned_shutdown_gives_the_job_back(
    new_person: NewPerson, database: MigratedDatabase
) -> None:
    person = new_person()
    run = person.new_run()

    async def scenario(queue: JobQueue) -> None:
        stop = asyncio.Event()
        stop.set()
        await loop.run_job(queue, await claimed(queue), stop, HANDLERS)
        again = await claimed(queue)
        assert again.attempt == 1  # shutdown does not use up an attempt
        await loop.run_job(queue, again, asyncio.Event(), HANDLERS)

    with_queue(database, scenario)

    assert person.get(f"/runs/{run}").json()["status"] == "completed"
