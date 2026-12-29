"""Search with the real models. Needs them in the `opsmind_models` volume; fails without them."""

import asyncio
import os
from pathlib import Path
from uuid import UUID

import pytest

from conftest import MigratedDatabase, NewPerson, Person
from opsmind.adapters.simulated import Scope
from opsmind.domain import evidence as e
from opsmind.domain.access import Role
from opsmind.models import gateway as g
from opsmind.persistence.jobs import JobQueue
from opsmind.persistence.readiness import create_runtime_engine
from opsmind.retrieval.encoders import DIMENSIONS, LocalModels
from opsmind.retrieval.episodes import ReviewedIncidents
from opsmind.retrieval.ingest import ingest
from opsmind.worker import loop
from scripted import ScriptedProvider
from test_approvals import value
from test_evidence import start_run
from test_investigation import start, work
from test_library import RUNBOOKS, ask, found, tenant  # noqa: F401 - tenant is a fixture
from test_runs import claimed, with_queue

DIRECTORY = Path(os.environ["OPSMIND_MODELS_DIRECTORY"])


@pytest.fixture(scope="module")
def models() -> LocalModels:
    return LocalModels(DIRECTORY)


def test_vectors_are_normalized(models: LocalModels) -> None:
    (vector,) = models.encoder().encode(["The queue is full."])
    assert len(vector) == DIMENSIONS
    assert abs(sum(value * value for value in vector) - 1) < 1e-4


@pytest.mark.parametrize(
    ("code", "query", "document"),
    [
        ("SIM-7F3A", "DB_POOL_TIMEOUT", "checkout-database-connections"),
        ("SIM-7F3A", "the pool ran out and purchases fail", "checkout-database-connections"),
        ("SIM-7F3A", "how do we undo the new software version", "release-rollback"),
        ("SIM-7F3A", "what should we tell our customers", "incident-communication"),
        ("SIM-7F3A", "the monitoring agent stopped recording", "missing-telemetry"),
        ("SIM-B19C", "too many visitors at the same time", "catalog-capacity"),
    ],
)
@pytest.mark.parametrize("mode", ["hybrid", "dense"])
def test_questions_find_the_right_runbook(
    database: MigratedDatabase,
    tenant: str,  # noqa: F811
    models: LocalModels,
    code: str,
    query: str,
    document: str,
    mode: e.SearchMode,
) -> None:
    result = ingest(database.owner_url, tenant, RUNBOOKS, models.encoder())
    assert result.truncated == 0
    answer = found(ask(database, tenant, e.SearchDocs(query=query, mode=mode), code, models))
    assert answer.path == mode
    # Someone reads the first few results. An exact error code has to be the very first.
    places = 1 if query == query.upper() else 3
    assert document in [passage.document for passage in answer.passages[:places]]


def test_collection_uses_the_real_models_through_mcp(
    analyst: Person,
    database: MigratedDatabase,
    models: LocalModels,
) -> None:
    ingest(database.owner_url, analyst.tenant, RUNBOOKS, models.encoder())
    run = start_run(analyst, "SIM-7F3A")

    async def work(queue: JobQueue) -> None:
        handlers = loop.handlers(database.reader_url, DIRECTORY)
        await loop.run_job(queue, await claimed(queue), asyncio.Event(), handlers)

    with_queue(database, work)
    guidance = analyst.get(f"/runs/{run}/evidence").json()[-1]
    data = guidance["result"]["data"]
    assert data["path"] == "hybrid"
    assert data["embedding_model"].startswith("sentence-transformers/")
    assert data["reranking_model"].startswith("cross-encoder/")
    assert data["passages"][0]["document"] == "checkout-database-connections"


def test_reviewed_incidents_are_found_by_meaning(
    analyst: Person,
    new_person: NewPerson,
    database: MigratedDatabase,
    models: LocalModels,
) -> None:
    approver = new_person(Role.APPROVER, tenant=analyst.tenant)
    for title, cause in (
        ("Expired certificate", "The TLS certificate was not renewed."),
        ("Pool limit cut", "Too few database connections were allowed."),
    ):
        run = start(analyst)
        work(database, ScriptedProvider(analysis=g.ModelError(g.FailureCode.REFUSED)))
        body = {"title": title, "symptoms": title, "cause": cause, "outcome": "Fixed."}
        assert approver.post(f"/runs/{run}/episode", body).status_code == 201

    data = next(d for d in analyst.get("/datasets").json() if d["code"] == "SIM-E62D")
    tenant_id = value(database, "SELECT id FROM opsmind.tenants WHERE slug = :s", s=analyst.tenant)

    async def search() -> e.ToolResult:
        engine = create_runtime_engine(database.reader_url)
        scope = Scope(tenant_id=tenant_id, snapshot_id=UUID(data["id"]), services=["orders-api"])
        try:
            return await ReviewedIncidents(engine, scope, models).run(
                # No word of this is in either incident.
                e.SearchReviewedIncidents(query="postgres sessions exhausted by requests")
            )
        finally:
            await engine.dispose()

    found_ones = asyncio.run(search()).data
    assert isinstance(found_ones, e.Episodes)
    assert found_ones.path == "hybrid"
    assert found_ones.episodes[0].title == "Pool limit cut"
