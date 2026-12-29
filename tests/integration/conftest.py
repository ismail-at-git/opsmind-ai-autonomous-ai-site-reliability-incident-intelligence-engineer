"""Fixtures for the disposable database started by compose.test.yaml.

A missing variable is an error, not a skip: a skipped database test must not look like a pass.
"""

import os
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, create_engine, text

from opsmind.administration import create_tenant, create_user, seed_snapshots
from opsmind.api.app import create_database_app
from opsmind.api.capabilities import AiStatus
from opsmind.domain.access import Role
from opsmind.persistence.migrations import head_revision, upgrade


@dataclass(frozen=True)
class MigratedDatabase:
    owner_url: str
    app_url: str
    worker_url: str
    reader_url: str
    ready_before_migration: tuple[int, dict[str, str]]


def get_ready(app_url: str, revision: str) -> tuple[int, dict[str, str]]:
    with TestClient(create_database_app(app_url, revision)) as client:
        response = client.get("/api/v1/health/ready")
    return response.status_code, response.json()


@pytest.fixture(scope="session")
def database() -> MigratedDatabase:
    owner_url, app_url = os.environ["TEST_OWNER_URL"], os.environ["TEST_APP_URL"]
    before = get_ready(app_url, head_revision())
    upgrade(owner_url)
    return MigratedDatabase(
        owner_url, app_url, os.environ["TEST_WORKER_URL"], os.environ["TEST_READER_URL"], before
    )


@pytest.fixture
def app_engine(database: MigratedDatabase) -> Iterator[Engine]:
    engine = create_engine(database.app_url)
    yield engine
    engine.dispose()


PASSWORD = "correct horse battery"  # noqa: S105 - test account
ORIGIN = {"Origin": "http://testserver"}


@dataclass
class Person:
    """A signed-in browser."""

    client: TestClient
    email: str
    tenant: str
    csrf: str = ""
    services: list[dict[str, str]] = field(default_factory=list)

    def login(self) -> None:
        response = self.client.post(
            "/api/v1/session", json={"email": self.email, "password": PASSWORD}, headers=ORIGIN
        )
        assert response.status_code == 200, response.text
        self.csrf = response.json()["csrf_token"]
        self.services = self.client.get("/api/v1/services").json()

    def post(self, path: str, body: object = None, key: str | None = None) -> Response:
        headers = {**ORIGIN, "X-CSRF-Token": self.csrf, "Idempotency-Key": key or str(uuid.uuid4())}
        return self.client.post(f"/api/v1{path}", json=body, headers=headers)

    def get(self, path: str) -> Response:
        return self.client.get(f"/api/v1{path}")

    def incident(self, **changes: str) -> dict[str, str]:
        return {
            "service_id": self.services[0]["id"],
            "title": "API returns 500s",
            "description": "Latency increased.",
            "reported_severity": "sev2",
            "window_start": "2026-01-01T10:00:00Z",
            "window_end": "2026-01-01T11:00:00Z",
            **changes,
        }

    def new_run(self) -> str:
        incident = self.post("/incidents", self.incident()).json()["id"]
        response = self.post(f"/incidents/{incident}/runs", {"kind": "queue_diagnostic"})
        assert response.status_code == 202, response.text
        return str(response.json()["id"])


NewPerson = Callable[..., Person]


@pytest.fixture
def new_person(database: MigratedDatabase) -> Iterator[NewPerson]:
    clients: list[TestClient] = []

    def make(*roles: Role, tenant: str | None = None) -> Person:
        slug = tenant or f"t-{uuid.uuid4().hex[:12]}"
        create_tenant(database.owner_url, slug, slug, ["checkout-api"])
        email = f"{uuid.uuid4().hex}@example.test"
        create_user(database.owner_url, email, PASSWORD, slug, roles or [Role.INVESTIGATOR])
        client = TestClient(create_database_app(database.app_url, head_revision()))
        client.__enter__()
        clients.append(client)
        person = Person(client, email, slug)
        person.login()
        return person

    yield make
    for client in clients:
        client.__exit__(None, None, None)


def sql(database: MigratedDatabase, statement: str) -> None:
    engine = create_engine(database.owner_url)
    with engine.begin() as connection:
        connection.execute(text(statement))
    engine.dispose()


@pytest.fixture
def analyst(new_person: NewPerson, database: MigratedDatabase) -> Person:
    sql(database, "UPDATE opsmind.jobs SET status = 'cancelled' WHERE status <> 'done'")
    person = new_person()
    seed_snapshots(database.owner_url, person.tenant, Path("fixtures/snapshots"))
    person.client.app.state.ai = AiStatus(provider="gemini", model="m", key_present=True)  # type: ignore[attr-defined]
    return person
