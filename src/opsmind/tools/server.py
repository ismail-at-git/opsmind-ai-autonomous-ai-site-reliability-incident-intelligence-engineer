"""The MCP server. The worker starts it as a child process and talks to it over stdio.

It gets a read-only database login and one short-lived capability. The capability decides the
tenant, snapshot and services, so no argument can widen the scope. stdout carries only protocol
messages.
"""

import hashlib
import logging
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from sqlalchemy import text

from opsmind.adapters.simulated import Scope, ScopeError, SimulatedEvidence
from opsmind.domain import evidence as e
from opsmind.persistence.readiness import create_runtime_engine
from opsmind.retrieval.encoders import LocalModels
from opsmind.retrieval.episodes import ReviewedIncidents
from opsmind.retrieval.search import RunbookSearch

logger = logging.getLogger("opsmind.tools")
READ_ONLY = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)


class Session:
    """The sources for this process, once the capability has been accepted."""

    source: SimulatedEvidence | None = None
    runbooks: RunbookSearch | None = None
    history: ReviewedIncidents | None = None

    async def answer(self, request: e.Request) -> e.ToolResult:
        if self.source is None or self.runbooks is None or self.history is None:
            return e.failure("capability_rejected")
        try:
            if isinstance(request, e.SearchDocs | e.GetPassage):
                return await self.runbooks.run(request)
            if isinstance(request, e.SearchReviewedIncidents | e.GetEpisode):
                return await self.history.run(request)
            return await self.source.run(request)
        except ScopeError:
            return e.failure("out_of_scope")
        except Exception as error:
            logger.error("tool failed: %s", type(error).__name__)
            return e.failure("source_unavailable")


session = Session()


@asynccontextmanager
async def lifespan(_: MCPServer[None]) -> AsyncIterator[None]:
    engine = create_runtime_engine(os.environ.pop("OPSMIND_READER_DATABASE_URL"))
    folder = os.environ.get("OPSMIND_MODELS_DIRECTORY")
    models = Path(folder) if folder else None
    capability = hashlib.sha256(os.environ.pop("OPSMIND_CAPABILITY").encode()).digest()
    try:
        async with engine.connect() as connection:
            row = (
                await connection.execute(
                    text("SELECT * FROM opsmind.resolve_capability(:hash)"), {"hash": capability}
                )
            ).one_or_none()
        if row is not None:
            scope = Scope(
                tenant_id=row.o_tenant, snapshot_id=row.o_snapshot, services=row.o_services
            )
            session.source = SimulatedEvidence(engine, scope)
            local = LocalModels(models)
            session.runbooks = RunbookSearch(engine, scope, local)
            session.history = ReviewedIncidents(engine, scope, local)
        yield
    finally:
        await engine.dispose()


server = MCPServer("opsmind-evidence", lifespan=lifespan, log_level="WARNING")


@server.tool(annotations=READ_ONLY)
async def summarize_logs(request: e.SummarizeLogs) -> e.ToolResult:
    """Count log records by level, error code and revision over the full window."""
    return await session.answer(request)


@server.tool(annotations=READ_ONLY)
async def search_logs(request: e.SearchLogs) -> e.ToolResult:
    """Read matching log records in order, one page at a time."""
    return await session.answer(request)


@server.tool(annotations=READ_ONLY)
async def get_metric_series(request: e.GetMetricSeries) -> e.ToolResult:
    """Read one metric, one value per minute."""
    return await session.answer(request)


@server.tool(annotations=READ_ONLY)
async def compare_windows(request: e.CompareWindows) -> e.ToolResult:
    """Compare one metric between a baseline window and the incident window."""
    return await session.answer(request)


@server.tool(annotations=READ_ONLY)
async def list_changes(request: e.ListChanges) -> e.ToolResult:
    """List deployments and configuration changes that overlap the window."""
    return await session.answer(request)


@server.tool(annotations=READ_ONLY)
async def get_change_diff(request: e.GetChangeDiff) -> e.ToolResult:
    """Read what one change altered."""
    return await session.answer(request)


@server.tool(annotations=READ_ONLY)
async def search_docs(request: e.SearchDocs) -> e.ToolResult:
    """Search the runbooks that applied to these services at the time of the incident."""
    return await session.answer(request)


@server.tool(annotations=READ_ONLY)
async def get_passage(request: e.GetPassage) -> e.ToolResult:
    """Read one runbook passage by its ID."""
    return await session.answer(request)


@server.tool(annotations=READ_ONLY)
async def search_reviewed_incidents(request: e.SearchReviewedIncidents) -> e.ToolResult:
    """Find earlier incidents with similar symptoms that a person has reviewed."""
    return await session.answer(request)


@server.tool(annotations=READ_ONLY)
async def get_episode(request: e.GetEpisode) -> e.ToolResult:
    """Read one reviewed incident by its ID."""
    return await session.answer(request)


if __name__ == "__main__":
    logging.basicConfig(stream=sys.stderr, level="WARNING")
    server.run("stdio")
