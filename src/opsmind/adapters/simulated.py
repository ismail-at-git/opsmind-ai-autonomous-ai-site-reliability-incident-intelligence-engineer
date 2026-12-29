"""Reads evidence from one stored snapshot. Limits are enforced again by the database role."""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from opsmind.domain import evidence as e
from opsmind.domain.aggregate import clip, covers, ratio, statistics_of

LOG_WHERE = "WHERE service = :service AND at >= :start AND at < :end"


class Scope(BaseModel):
    tenant_id: UUID
    snapshot_id: UUID
    services: frozenset[str]


class ScopeError(Exception):
    """The request names something outside this run's scope."""


def _window(window: e.Window) -> dict[str, Any]:
    return {"start": window.start, "end": window.end}


class SimulatedEvidence:
    def __init__(self, engine: AsyncEngine, scope: Scope) -> None:
        self.engine = engine
        self.scope = scope

    async def run(self, request: e.Request) -> e.ToolResult:
        service = getattr(request, "service", None)
        if service is not None and service not in self.scope.services:
            raise ScopeError
        async with self.engine.begin() as connection:
            await connection.execute(
                text(
                    "SELECT set_config('opsmind.tenant_id', :tenant, true), "
                    "set_config('opsmind.snapshot_id', :snapshot, true)"
                ),
                {"tenant": str(self.scope.tenant_id), "snapshot": str(self.scope.snapshot_id)},
            )
            match request:
                case e.SummarizeLogs():
                    return await self._summarize_logs(connection, request)
                case e.SearchLogs():
                    return await self._search_logs(connection, request)
                case e.GetMetricSeries():
                    return await self._series(connection, request)
                case e.CompareWindows():
                    return await self._compare(connection, request)
                case e.ListChanges():
                    return await self._changes(connection, request)
                case e.GetChangeDiff():
                    return await self._diff(connection, request)
        raise ScopeError

    async def _rows(
        self, connection: AsyncConnection, sql: str, values: dict[str, Any]
    ) -> Sequence[RowMapping]:
        return (await connection.execute(text(sql), values)).mappings().all()

    async def _gaps(self, connection: AsyncConnection, service: str, source: str) -> list[e.Gap]:
        found = await connection.scalar(text("SELECT gaps FROM opsmind.snapshots"))
        return [
            e.Gap.model_validate(gap)
            for gap in found or []
            if gap["service"] == service and gap["source"] == source
        ]

    async def _summarize_logs(
        self, connection: AsyncConnection, request: e.SummarizeLogs
    ) -> e.ToolResult:
        values = {"service": request.service, **_window(request.window)}
        rows = await self._rows(
            connection,
            "SELECT level, error_code, revision, count(*) AS count, min(at) AS first_at, "
            "max(at) AS last_at, min(id) AS example_id, count(*) FILTER "
            f"(WHERE ingested_at - at > interval '60 seconds') AS late "
            f"FROM opsmind.snapshot_logs {LOG_WHERE} GROUP BY level, error_code, revision "
            "ORDER BY (level = 'ERROR') DESC, count(*) DESC, error_code, revision",
            values,
        )
        groups = [e.LogGroup.model_validate(dict(row)) for row in rows]
        gaps = await self._gaps(connection, request.service, "logs")
        kept = groups[: e.MAX_LOG_GROUPS]
        late = sum(row["late"] for row in rows)
        return self._answer(
            request.window,
            gaps,
            bool(groups),
            e.LogSummary(total=sum(g.count for g in groups), groups=kept, late_records=late),
            source_ids=[group.example_id for group in kept],
            truncated=len(groups) > len(kept),
            notes=["Some records arrived late; order by event time."] if late else [],
        )

    async def _search_logs(
        self, connection: AsyncConnection, request: e.SearchLogs
    ) -> e.ToolResult:
        where = LOG_WHERE
        values: dict[str, Any] = {"service": request.service, **_window(request.window)}
        for column in ("level", "error_code"):
            if (wanted := getattr(request, column)) is not None:
                where += f" AND {column} = :{column}"
                values[column] = wanted
        total = await connection.scalar(
            text(f"SELECT count(*) FROM opsmind.snapshot_logs {where}"),
            values,
        )
        rows = await self._rows(
            connection,
            "SELECT id, at, ingested_at, level, error_code, revision, message "
            f"FROM opsmind.snapshot_logs {where} AND id > :cursor ORDER BY id LIMIT :n",
            {**values, "cursor": request.cursor or "", "n": request.limit + 1},
        )
        records = [e.LogRecord.model_validate(dict(row)) for row in rows[: request.limit]]
        more = len(rows) > request.limit
        return self._answer(
            request.window,
            await self._gaps(connection, request.service, "logs"),
            bool(records),
            e.LogRecords(total_matches=total or 0, records=records),
            source_ids=[record.id for record in records],
            truncated=more,
            next_cursor=records[-1].id if more else None,
        )

    async def _points(
        self, connection: AsyncConnection, service: str, metric: str, window: e.Window
    ) -> Sequence[RowMapping]:
        return await self._rows(
            connection,
            "SELECT at, value FROM opsmind.snapshot_metrics WHERE service = :service "
            "AND metric = :metric AND at >= :start AND at < :end ORDER BY at LIMIT :n",
            {"service": service, "metric": metric, "n": e.MAX_POINTS + 1, **_window(window)},
        )

    async def _unit(self, connection: AsyncConnection, metric: str) -> str:
        units = await connection.scalar(text("SELECT units FROM opsmind.snapshots"))
        return str((units or {}).get(metric, "unknown"))

    async def _series(
        self, connection: AsyncConnection, request: e.GetMetricSeries
    ) -> e.ToolResult:
        rows = await self._points(connection, request.service, request.metric, request.window)
        points = [e.Point.model_validate(dict(row)) for row in rows[: e.MAX_POINTS]]
        return self._answer(
            request.window,
            await self._gaps(connection, request.service, f"metric:{request.metric}"),
            bool(points),
            e.MetricSeries(
                metric=request.metric,
                unit=await self._unit(connection, request.metric),
                points=points,
            ),
            source_ids=[f"{request.service}/{request.metric}"],
            truncated=len(rows) > len(points),
            notes=["One value per minute."],
        )

    async def _compare(
        self, connection: AsyncConnection, request: e.CompareWindows
    ) -> e.ToolResult:
        statistics = []
        for window in (request.baseline, request.incident):
            rows = await self._points(connection, request.service, request.metric, window)
            statistics.append(statistics_of(request.metric, [row["value"] for row in rows]))
        baseline, incident = statistics
        gaps = await self._gaps(connection, request.service, f"metric:{request.metric}")
        notes = ["Calculated from one value per minute."]
        if request.metric in e.PERCENTILE_METRICS:
            notes.append("Median of per-minute p95 values. This is not the p95 of the window.")
        result = self._answer(
            request.incident,
            gaps,
            baseline is not None and incident is not None,
            e.Comparison(
                metric=request.metric,
                unit=await self._unit(connection, request.metric),
                baseline=baseline,
                incident=incident,
                median_ratio=ratio(baseline, incident),
            ),
            source_ids=[f"{request.service}/{request.metric}"],
            notes=notes,
        )
        earlier = clip(gaps, request.baseline.start, request.baseline.end)
        return result.model_copy(update={"gaps": [*earlier, *result.gaps]})

    async def _changes(self, connection: AsyncConnection, request: e.ListChanges) -> e.ToolResult:
        rows = await self._rows(
            connection,
            "SELECT id, service, change_type, revision, started_at, finished_at, summary "
            "FROM opsmind.snapshot_changes WHERE started_at < :end AND finished_at >= :start "
            "AND service = ANY(:services) ORDER BY started_at, id LIMIT 50",
            {
                **_window(request.window),
                "services": [request.service] if request.service else sorted(self.scope.services),
            },
        )
        changes = [e.Change.model_validate(dict(row)) for row in rows]
        return e.ToolResult(
            status=e.ResultStatus.OK if changes else e.ResultStatus.EMPTY,
            data=e.Changes(changes=changes),
            source_ids=[change.id for change in changes],
            notes=["A change near an incident is not proof that it caused the incident."],
        )

    async def _diff(self, connection: AsyncConnection, request: e.GetChangeDiff) -> e.ToolResult:
        rows = await self._rows(
            connection,
            "SELECT id, service, change_type, revision, started_at, finished_at, summary, diff "
            "FROM opsmind.snapshot_changes WHERE id = :id AND service = ANY(:services)",
            {"id": request.change_id, "services": sorted(self.scope.services)},
        )
        if not rows:
            return e.ToolResult(status=e.ResultStatus.EMPTY)
        change = dict(rows[0])
        entries = [e.DiffEntry.model_validate(entry) for entry in change.pop("diff")]
        return e.ToolResult(
            status=e.ResultStatus.OK,
            data=e.ChangeDiff(change=e.Change.model_validate(change), entries=entries),
            source_ids=[request.change_id],
        )

    @staticmethod
    def _answer(
        window: e.Window, gaps: list[e.Gap], found: bool, data: e.Data, **extra: Any
    ) -> e.ToolResult:
        """Nothing found means "empty" only if the source was recording for some of the window."""
        status = e.ResultStatus.OK
        if not found:
            missing = covers(gaps, window.start, window.end)
            status = e.ResultStatus.UNAVAILABLE if missing else e.ResultStatus.EMPTY
        return e.ToolResult(
            status=status, data=data, gaps=clip(gaps, window.start, window.end), **extra
        )
