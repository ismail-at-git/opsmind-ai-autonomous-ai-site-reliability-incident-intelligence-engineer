"""Collects a fixed set of evidence through the MCP tools. It uses no AI and draws no conclusion."""

import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncConnection

from opsmind.domain import evidence as e
from opsmind.persistence import evidence as ledger
from opsmind.security import digest, new_token
from opsmind.tools.broker import ToolBroker, open_broker
from opsmind.worker.context import JobContext, Outcome, StepResult
from opsmind.worker.describe import describe
from opsmind.workflows.policy import baseline_of

METRICS: tuple[e.Metric, ...] = (
    "request_rate",
    "error_rate",
    "latency_p95",
    "cpu_utilization",
    "db_pool_wait_p95",
)
MAX_DIFFS = 3


def evidence_collection(
    reader_url: str, models: Path | None
) -> Callable[[JobContext], Awaitable[Outcome]]:
    async def handler(context: JobContext) -> Outcome:
        queue, job = context.queue, context.job
        token = new_token()
        async with queue.database.tenant(job.tenant_id) as connection:
            scope = await ledger.run_scope(connection, job.run_id)
            if scope is None:
                raise RuntimeError("the incident has no dataset")
            await ledger.grant_capability(connection, job, scope, digest(token))
        try:
            async with open_broker(reader_url, token, models) as broker:
                await _collect(context, broker, scope)
        finally:
            async with queue.database.tenant(job.tenant_id) as connection:
                await ledger.revoke_capabilities(connection, job.run_id)
        return Outcome()

    return handler


async def _collect(context: JobContext, broker: ToolBroker, scope: ledger.RunScope) -> None:
    async def ask(tool: str, request: e.Request) -> ledger.Collected:
        started = time.monotonic()
        result = await broker.call(tool, request)
        return ledger.Collected(tool, request, result, round((time.monotonic() - started) * 1000))

    def step(key: str, tool: str, request: e.Request) -> Awaitable[None]:
        async def work() -> StepResult:
            return finished([await ask(tool, request)])

        return context.step(key, tool, work)

    def finished(items: list[ledger.Collected]) -> StepResult:
        async def save(connection: AsyncConnection) -> None:
            for item in items:
                await ledger.save_evidence(connection, context.job, scope, item)

        return StepResult(" ".join(describe(item.tool, item.result) for item in items), save)

    window, baseline = scope.window, baseline_of(scope.window)
    around = e.Window(start=baseline.start, end=window.end)

    for service in scope.services:
        await step(
            f"logs:{service}", "summarize_logs", e.SummarizeLogs(service=service, window=window)
        )
    await step(
        "errors",
        "search_logs",
        e.SearchLogs(service=scope.service, window=window, level="ERROR", limit=10),
    )
    for metric in METRICS:
        await step(
            f"metric:{metric}",
            "compare_windows",
            e.CompareWindows(
                service=scope.service, metric=metric, baseline=baseline, incident=window
            ),
        )
    for service in scope.services:
        if service != scope.service:
            await step(
                f"dependency:{service}",
                "compare_windows",
                e.CompareWindows(
                    service=service, metric="latency_p95", baseline=baseline, incident=window
                ),
            )

    async def changes() -> StepResult:
        listed = await ask("list_changes", e.ListChanges(window=around))
        items = [listed]
        if isinstance(listed.result.data, e.Changes):
            for change in listed.result.data.changes[-MAX_DIFFS:]:
                items.append(await ask("get_change_diff", e.GetChangeDiff(change_id=change.id)))
        return finished(items)

    await context.step("changes", "list_changes", changes)

    async def guidance() -> StepResult:
        async with context.queue.database.tenant(context.job.tenant_id) as connection:
            query = await ledger.guidance_query(connection, context.job.run_id)
        return finished([await ask("search_docs", e.SearchDocs(query=query))])

    await context.step("guidance", "search_docs", guidance)
