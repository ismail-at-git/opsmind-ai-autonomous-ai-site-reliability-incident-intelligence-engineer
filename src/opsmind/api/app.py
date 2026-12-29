"""Builds the FastAPI application."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, Response, status
from pydantic import BaseModel

from opsmind.api import approvals, capabilities, evidence, incidents, sessions
from opsmind.api.errors import ErrorResponse, RequestGuard, add_error_handlers
from opsmind.api.web import SecurityHeaders
from opsmind.domain.export import Prices
from opsmind.persistence.database import Database
from opsmind.persistence.readiness import (
    DatabaseState,
    Readiness,
    SchemaState,
    check_readiness,
    create_runtime_engine,
)

ReadinessCheck = Callable[[], Awaitable[Readiness]]
Shutdown = Callable[[], Awaitable[None]]


class LiveResponse(BaseModel):
    status: Literal["alive"] = "alive"


class ReadyResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    database: DatabaseState
    # "schema" is already a method name on Pydantic models.
    database_schema: SchemaState


async def _nothing_to_close() -> None:
    return None


def create_app(check: ReadinessCheck, shutdown: Shutdown = _nothing_to_close) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await shutdown()

    app = FastAPI(title="OpsMind AI", version="0.1.0", lifespan=lifespan)
    app.add_middleware(SecurityHeaders)
    app.add_middleware(RequestGuard)
    add_error_handlers(app)

    @app.get("/api/v1/health/live", tags=["health"])
    async def live() -> LiveResponse:
        """The process is running. This says nothing about the database."""
        return LiveResponse()

    @app.get(
        "/api/v1/health/ready",
        tags=["health"],
        responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadyResponse}},
    )
    async def ready(response: Response) -> ReadyResponse:
        """The database is reachable and its schema matches this version of the code."""
        result = await check()
        if not result.ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadyResponse(
            status="ready" if result.ready else "not_ready",
            database=result.database,
            database_schema=result.schema,
        )

    return app


def create_database_app(
    database_url: str,
    expected_revision: str,
    *,
    secure_cookies: bool = False,
    ai: capabilities.AiStatus | None = None,
    prices: Prices | None = None,
) -> FastAPI:
    engine = create_runtime_engine(database_url)

    async def check() -> Readiness:
        return await check_readiness(engine, expected_revision)

    app = create_app(check, engine.dispose)
    app.state.database = Database(engine)
    app.state.secure_cookies = secure_cookies
    app.state.ai = ai or capabilities.AiStatus()
    app.state.prices = prices
    failures: dict[int | str, dict[str, Any]] = {
        code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 429, 503)
    }
    app.include_router(sessions.router, responses=failures)
    app.include_router(incidents.router, responses=failures)
    app.include_router(evidence.router, responses=failures)
    app.include_router(approvals.router, responses=failures)
    app.include_router(capabilities.router, responses=failures)
    return app
