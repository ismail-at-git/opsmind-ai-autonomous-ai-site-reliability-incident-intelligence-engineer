"""The only way for the application to call evidence tools."""

import asyncio
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, MCPError, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult
from pydantic import ValidationError

from opsmind.domain import evidence as e

logger = logging.getLogger(__name__)

TOOL_TIMEOUT_SECONDS = 10
# The first search loads both models from disk, which can take a while on a busy computer.
SEARCH_TIMEOUT_SECONDS = 90
START_TIMEOUT_SECONDS = 30
MAX_CALLS = 24


class ToolServerError(Exception):
    """The evidence server did not start or does not offer the tools we expect."""


class ToolBroker:
    def __init__(self, session: ClientSession, allowed: frozenset[str]) -> None:
        self._session = session
        self._allowed = allowed
        self.calls = 0

    async def call(self, tool: str, request: e.Request) -> e.ToolResult:
        """Check the name, the input and the budget here. The server checks its scope again."""
        if tool not in self._allowed or type(request) is not e.TOOL_REQUESTS.get(tool):
            return e.failure("tool_not_allowed")
        if self.calls >= MAX_CALLS:
            return e.failure("budget_exhausted")
        self.calls += 1
        try:
            seconds = SEARCH_TIMEOUT_SECONDS if tool.startswith("search_") else TOOL_TIMEOUT_SECONDS
            async with asyncio.timeout(seconds):
                answer = await self._session.call_tool(tool, {"request": e.normalized(request)})
        except TimeoutError:
            return e.failure("timeout")
        except MCPError as error:
            logger.warning("evidence tool %s failed: %s", tool, type(error).__name__)
            return e.failure("server_error")
        if not isinstance(answer, CallToolResult) or answer.is_error:
            return e.failure("rejected")
        try:
            return e.ToolResult.model_validate(answer.structured_content)
        except ValidationError:
            return e.failure("invalid_result")


@asynccontextmanager
async def open_broker(
    reader_url: str,
    capability: str,
    models: Path | None = None,
    allowed: frozenset[str] = frozenset(e.TOOL_REQUESTS),
) -> AsyncIterator[ToolBroker]:
    """Start our own server with fixed arguments. The SDK adds only basics such as PATH to its
    environment, so other secrets of the worker are not passed on."""
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "opsmind.tools.server"],
        env={
            "OPSMIND_READER_DATABASE_URL": reader_url,
            "OPSMIND_CAPABILITY": capability,
            "PYTHONDONTWRITEBYTECODE": "1",
            "HF_HUB_OFFLINE": "1",
            **({"OPSMIND_MODELS_DIRECTORY": str(models)} if models else {}),
        },
    )
    try:
        async with stdio_client(parameters) as streams, ClientSession(*streams) as session:
            try:
                async with asyncio.timeout(START_TIMEOUT_SECONDS):
                    await session.initialize()
                    offered = {tool.name for tool in (await session.list_tools()).tools}
            except (TimeoutError, MCPError) as error:
                raise ToolServerError("the evidence server did not start") from error
            if offered != set(e.TOOL_REQUESTS):
                raise ToolServerError("the evidence server offers unexpected tools")
            yield ToolBroker(session, allowed)
    except BaseExceptionGroup as group:
        # The SDK wraps whatever is raised inside in a group. The worker has to recognise a
        # cancellation, a shutdown or a lost lease, so give it the original.
        found: BaseException = group
        while isinstance(found, BaseExceptionGroup) and len(found.exceptions) == 1:
            found = found.exceptions[0]
        raise found from None
