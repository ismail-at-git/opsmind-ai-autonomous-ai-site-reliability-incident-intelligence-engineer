import pytest
from fastapi.testclient import TestClient

from opsmind.api.app import create_app
from opsmind.persistence.readiness import UNAVAILABLE, DatabaseState, Readiness, SchemaState


@pytest.mark.parametrize(
    ("readiness", "code", "body"),
    [
        (
            Readiness(DatabaseState.OK, SchemaState.CURRENT),
            200,
            {"status": "ready", "database": "ok", "database_schema": "current"},
        ),
        (
            Readiness(DatabaseState.OK, SchemaState.NOT_CURRENT),
            503,
            {"status": "not_ready", "database": "ok", "database_schema": "not_current"},
        ),
        (
            UNAVAILABLE,
            503,
            {"status": "not_ready", "database": "unavailable", "database_schema": "unknown"},
        ),
    ],
)
def test_ready_reports_the_real_state(
    readiness: Readiness, code: int, body: dict[str, str]
) -> None:
    async def check() -> Readiness:
        return readiness

    with TestClient(create_app(check)) as client:
        response = client.get("/api/v1/health/ready")

    assert response.status_code == code
    assert response.json() == body
    assert response.headers["cache-control"] == "no-store"


def test_live_does_not_ask_the_database() -> None:
    async def check() -> Readiness:
        raise AssertionError("liveness must not depend on the database")

    with TestClient(create_app(check)) as client:
        response = client.get("/api/v1/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "alive"}
