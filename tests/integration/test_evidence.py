"""Evidence tools through the real MCP server, started as a child process over stdio."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import create_engine, text

from conftest import MigratedDatabase, NewPerson, Person, sql
from opsmind.administration import seed_snapshots
from opsmind.domain import evidence as e
from opsmind.persistence import evidence as ledger
from opsmind.persistence.jobs import JobQueue
from opsmind.retrieval.ingest import ingest
from opsmind.security import digest, new_token
from opsmind.tools.broker import MAX_CALLS, ToolBroker, open_broker
from opsmind.worker import loop
from test_library import RUNBOOKS, TestEncoder
from test_runs import claimed, with_queue

SNAPSHOTS = Path("fixtures/snapshots")


@pytest.fixture
def analyst(new_person: NewPerson, database: MigratedDatabase) -> Person:
    sql(database, "UPDATE opsmind.jobs SET status = 'cancelled' WHERE status <> 'done'")
    person = new_person()
    seed_snapshots(database.owner_url, person.tenant, SNAPSHOTS)
    seed_snapshots(database.owner_url, person.tenant, SNAPSHOTS)  # repeating is safe
    return person


def start_run(person: Person, code: str) -> str:
    data = next(item for item in person.get("/datasets").json() if item["code"] == code)
    body = person.incident(
        service_id=data["service_id"],
        snapshot_id=data["id"],
        window_start=data["window_start"],
        window_end=data["window_end"],
    )
    created = person.post("/incidents", body)
    assert created.status_code == 201, created.text
    run = person.post(f"/incidents/{created.json()['id']}/runs", {"kind": "evidence_collection"})
    assert run.status_code == 202, run.text
    return str(run.json()["id"])


def with_broker[T](
    person: Person,
    database: MigratedDatabase,
    code: str,
    action: Callable[[ToolBroker, ledger.RunScope], Awaitable[T]],
) -> T:
    start_run(person, code)

    async def scenario(queue: JobQueue) -> T:
        job = await claimed(queue)
        token = new_token()
        async with queue.database.tenant(job.tenant_id) as connection:
            scope = await ledger.run_scope(connection, job.run_id)
            assert scope is not None
            await ledger.grant_capability(connection, job, scope, digest(token))
        async with open_broker(database.reader_url, token) as broker:
            return await action(broker, scope)

    return with_queue(database, scenario)


def test_collection_run_fills_the_ledger(analyst: Person, database: MigratedDatabase) -> None:
    ingest(database.owner_url, analyst.tenant, RUNBOOKS, TestEncoder())
    run = start_run(analyst, "SIM-7F3A")

    async def work(queue: JobQueue) -> None:
        handlers = loop.handlers(database.reader_url)
        await loop.run_job(queue, await claimed(queue), asyncio.Event(), handlers)

    with_queue(database, work)

    result = analyst.get(f"/runs/{run}").json()
    assert result["status"] == "completed", analyst.get(f"/runs/{run}/events").json()
    items = analyst.get(f"/runs/{run}/evidence").json()
    assert [item["number"] for item in items] == list(range(1, len(items) + 1))
    assert {item["tool"] for item in items} == set(e.TOOL_REQUESTS) - {
        "get_metric_series",
        "get_passage",
        # Earlier incidents belong to an investigation, not to plain collection.
        "search_reviewed_incidents",
        "get_episode",
    }
    assert {item["result"]["status"] for item in items} == {"ok"}
    guidance = items[-1]
    assert guidance["evidence_class"] == "guidance"
    assert "DB_POOL_TIMEOUT" in guidance["request"]["query"]
    # No models in this image: the search still works, and says what it could not do.
    assert guidance["result"]["data"]["path"] == "lexical_only"
    assert guidance["result"]["data"]["embedding_model"] is None
    assert analyst.get(f"/evidence/{items[0]['id']}").json() == items[0]

    engine = create_engine(database.owner_url)
    with engine.connect() as connection:
        left = connection.scalar(
            text("SELECT count(*) FROM opsmind.capabilities WHERE run_id = :run"), {"run": run}
        )
    engine.dispose()
    assert left == 0


def test_evidence_is_private_to_its_tenant(
    analyst: Person, new_person: NewPerson, database: MigratedDatabase
) -> None:
    test_collection_run_fills_the_ledger(analyst, database)
    stranger = new_person()
    incident = analyst.get("/incidents").json()["items"][0]["id"]
    run = analyst.get(f"/incidents/{incident}/runs").json()[0]["id"]
    item = analyst.get(f"/runs/{run}/evidence").json()[0]["id"]

    assert stranger.get(f"/runs/{run}/evidence").status_code == 404
    assert stranger.get(f"/evidence/{item}").status_code == 404
    assert stranger.get("/datasets").json() == []


def test_limits_scope_and_repeatability(analyst: Person, database: MigratedDatabase) -> None:
    async def scenario(broker: ToolBroker, scope: ledger.RunScope) -> None:
        search = e.SearchLogs(service="checkout-api", window=scope.window, level="ERROR", limit=50)
        first = await broker.call("search_logs", search)
        assert first == await broker.call("search_logs", search)

        # The total covers the whole window, and the pages together contain every record.
        assert isinstance(first.data, e.LogRecords)
        assert first.truncated
        seen, page = list(first.source_ids), first
        while page.next_cursor:
            page = await broker.call(
                "search_logs", search.model_copy(update={"cursor": page.next_cursor})
            )
            seen += page.source_ids
        assert len(seen) == len(set(seen)) == first.data.total_matches > 50

        nothing = await broker.call(
            "search_logs", search.model_copy(update={"error_code": "NO_SUCH_CODE"})
        )
        assert nothing.status is e.ResultStatus.EMPTY

        outside = await broker.call(
            "summarize_logs", e.SummarizeLogs(service="orders-api", window=scope.window)
        )
        assert outside.error_code == "out_of_scope"
        unknown = await broker.call("get_change_diff", e.GetChangeDiff(change_id="chg-310"))
        assert unknown.status is e.ResultStatus.EMPTY  # exists only in another dataset
        wrong = await broker.call("drop_tables", search)
        assert wrong.error_code == "tool_not_allowed"

        # Skip the broker: the server has to refuse bad input by itself.
        raw = await broker._session.call_tool(
            "search_logs", {"request": {**e.normalized(search), "tenant_id": "x"}}
        )
        assert getattr(raw, "is_error", False)

        while broker.calls < MAX_CALLS:
            await broker.call("search_logs", search)
        over = await broker.call("search_logs", search)
        assert over.error_code == "budget_exhausted"

    with_broker(analyst, database, "SIM-7F3A", scenario)


def test_expired_or_invented_capability_reads_nothing(database: MigratedDatabase) -> None:
    async def scenario() -> e.ToolResult:
        async with open_broker(database.reader_url, "invented") as broker:
            window = e.Window(
                start=datetime.fromisoformat("2026-03-10T14:00:00Z"),
                end=datetime.fromisoformat("2026-03-10T15:00:00Z"),
            )
            return await broker.call("list_changes", e.ListChanges(window=window))

    assert asyncio.run(scenario()).error_code == "capability_rejected"


def test_missing_telemetry_is_not_reported_as_quiet(
    analyst: Person, database: MigratedDatabase
) -> None:
    async def scenario(broker: ToolBroker, scope: ledger.RunScope) -> None:
        start = scope.window.start
        gap = e.Window(start=start, end=start + timedelta(minutes=20))
        for tool, request in (
            ("summarize_logs", e.SummarizeLogs(service="inventory-api", window=gap)),
            (
                "get_metric_series",
                e.GetMetricSeries(service="inventory-api", metric="latency_p95", window=gap),
            ),
        ):
            result = await broker.call(tool, request)
            assert result.status is e.ResultStatus.UNAVAILABLE
            assert result.gaps

        whole = await broker.call(
            "summarize_logs", e.SummarizeLogs(service="orders-api", window=scope.window)
        )
        assert isinstance(whole.data, e.LogSummary)
        assert whole.data.late_records > 0

    with_broker(analyst, database, "SIM-E62D", scenario)


def snapshot(code: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((SNAPSHOTS / f"{code}.json").read_text(encoding="utf-8"))
    return data


def errors_by_revision(data: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in data["logs"]:
        if record["level"] == "ERROR":
            counts[record["revision"]] = counts.get(record["revision"], 0) + 1
    return counts


def test_datasets_contain_what_is_needed_to_tell_causes_apart() -> None:
    """Private expectations. Nothing here is available to the application."""
    regression = errors_by_revision(snapshot("SIM-7F3A"))
    load = errors_by_revision(snapshot("SIM-B19C"))

    assert set(regression) == {"cfg-58"}  # only instances with the change fail
    assert set(load) == {"cat-5.3.2", "cat-5.4.0"}  # old and new revisions fail alike
    assert 0.6 < load["cat-5.3.2"] / load["cat-5.4.0"] < 1.6
    assert snapshot("SIM-E62D")["gaps"]


@pytest.mark.parametrize("path", sorted(SNAPSHOTS.glob("*.json")), ids=lambda path: path.stem)
def test_datasets_do_not_give_the_answer_away(path: Path) -> None:
    raw = path.read_text(encoding="utf-8").lower()

    for word in ("root cause", "regression", "caused by", "misconfig", "ambiguous", "distract"):
        assert word not in raw


def test_dataset_must_fit_the_incident(analyst: Person) -> None:
    data = analyst.get("/datasets").json()[0]
    body = analyst.incident(service_id=data["service_id"], snapshot_id=data["id"])

    response = analyst.post("/incidents", body)
    assert response.json()["error"]["code"] == "dataset_mismatch"

    plain = analyst.post("/incidents", analyst.incident()).json()["id"]
    run = analyst.post(f"/incidents/{plain}/runs", {"kind": "evidence_collection"})
    assert run.json()["error"]["code"] == "no_dataset"
    assert UUID(plain)
