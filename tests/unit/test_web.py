from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from opsmind.api.app import create_app
from opsmind.api.web import add_web
from opsmind.persistence.readiness import UNAVAILABLE, Readiness


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<title>OpsMind AI</title>", encoding="utf-8")
    (tmp_path / "assets" / "app.js").write_text("1", encoding="utf-8")

    async def check() -> Readiness:
        return UNAVAILABLE

    app = create_app(check)
    add_web(app, tmp_path)
    return TestClient(app)


@pytest.mark.parametrize("path", ["/", "/status", "/a/deep/link"])
def test_browser_routes_return_the_page(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert "OpsMind AI" in response.text
    assert "default-src 'self'" in response.headers["content-security-policy"]


def test_the_page_never_hides_a_missing_api_route(client: TestClient) -> None:
    assert client.get("/api/v1/nothing").status_code == 404
    assert client.get("/assets/nothing.js").status_code == 404
    assert client.get("/api/v1/health/ready").status_code == 503


def test_a_missing_build_stops_startup(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        add_web(FastAPI(), tmp_path)
