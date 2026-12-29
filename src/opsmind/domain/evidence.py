"""Typed requests and results shared by every evidence source, simulated or real."""

from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

MAX_WINDOW = timedelta(hours=6)
MAX_LOG_RECORDS = 50
MAX_LOG_GROUPS = 20
MAX_POINTS = 400

Name = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,60}$")]
Metric = Literal[
    "request_rate",
    "error_rate",
    "latency_p95",
    "cpu_utilization",
    "db_pool_in_use",
    "db_pool_wait_p95",
]
PERCENTILE_METRICS = frozenset({"latency_p95", "db_pool_wait_p95"})


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Window(Request):
    """Includes the start and excludes the end."""

    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not self.start < self.end:
            raise ValueError("the window must end after it starts")
        if self.end - self.start > MAX_WINDOW:
            raise ValueError("the window can cover at most 6 hours")
        return self


class SummarizeLogs(Request):
    service: Name
    window: Window


class SearchLogs(Request):
    service: Name
    window: Window
    level: Literal["INFO", "WARN", "ERROR"] | None = None
    error_code: Annotated[str, Field(pattern=r"^[A-Z0-9_]{1,60}$")] | None = None
    limit: Annotated[int, Field(ge=1, le=MAX_LOG_RECORDS)] = 20
    cursor: Annotated[str, Field(pattern=r"^log-\d{5}$")] | None = None


class GetMetricSeries(Request):
    service: Name
    metric: Metric
    window: Window


class CompareWindows(Request):
    service: Name
    metric: Metric
    baseline: Window
    incident: Window


class ListChanges(Request):
    window: Window
    service: Name | None = None


class GetChangeDiff(Request):
    change_id: Annotated[str, Field(pattern=r"^chg-\d{1,8}$")]


SearchMode = Literal["hybrid", "dense"]


class SearchDocs(Request):
    query: Annotated[str, Field(min_length=1, max_length=400)]
    service: Name | None = None
    mode: SearchMode = "hybrid"
    rerank: bool = True
    limit: Annotated[int, Field(ge=1, le=5)] = 5


class GetPassage(Request):
    passage_id: UUID


class SearchReviewedIncidents(Request):
    query: Annotated[str, Field(min_length=1, max_length=400)]
    limit: Annotated[int, Field(ge=1, le=3)] = 3


class GetEpisode(Request):
    episode_id: UUID


class LogGroup(BaseModel):
    level: str
    error_code: str | None
    revision: str
    count: int
    first_at: datetime
    last_at: datetime
    example_id: str


class LogSummary(BaseModel):
    kind: Literal["log_summary"] = "log_summary"
    total: int
    groups: list[LogGroup]
    late_records: int = Field(description="Ingested more than 60 seconds after they happened.")


class LogRecord(BaseModel):
    id: str
    at: datetime
    ingested_at: datetime
    level: str
    error_code: str | None
    revision: str
    message: str


class LogRecords(BaseModel):
    kind: Literal["log_records"] = "log_records"
    total_matches: int = Field(description="Counted over the full window before the limit.")
    records: list[LogRecord]


class Point(BaseModel):
    at: datetime
    value: float


class MetricSeries(BaseModel):
    kind: Literal["metric_series"] = "metric_series"
    metric: Metric
    unit: str
    points: list[Point]


class WindowStatistics(BaseModel):
    samples: int
    minimum: float
    maximum: float
    median: float
    mean: float | None = Field(description="Absent for percentiles, which cannot be averaged.")


class Comparison(BaseModel):
    kind: Literal["comparison"] = "comparison"
    metric: Metric
    unit: str
    baseline: WindowStatistics | None
    incident: WindowStatistics | None
    median_ratio: float | None


class Change(BaseModel):
    id: str
    service: str
    change_type: str
    revision: str
    started_at: datetime
    finished_at: datetime
    summary: str


class Changes(BaseModel):
    kind: Literal["changes"] = "changes"
    changes: list[Change]


class DiffEntry(BaseModel):
    key: str
    before: str | None
    after: str | None


class ChangeDiff(BaseModel):
    kind: Literal["change_diff"] = "change_diff"
    change: Change
    entries: list[DiffEntry]


class Passage(BaseModel):
    """`text` is an exact copy of the named lines of this version of the runbook."""

    id: UUID
    document: str
    version: int
    document_fingerprint: str
    title: str
    service: str | None = Field(description="Absent when the runbook applies to every service.")
    heading: str
    start_line: int
    end_line: int
    text: str


class Candidate(BaseModel):
    """How one passage did at each stage. Scores order results; they are not probabilities."""

    passage_id: UUID
    dense_rank: int | None = None
    lexical_rank: int | None = None
    fused_rank: int
    rerank_score: float | None = None
    exact_identifier: bool = False


class Passages(BaseModel):
    kind: Literal["passages"] = "passages"
    path: Literal["hybrid", "dense", "lexical_only"] = Field(
        description="The search that really ran. lexical_only means the models were missing."
    )
    index: str
    embedding_model: str | None
    reranking_model: str | None
    passages: list[Passage]
    candidates: list[Candidate]


class PassageText(BaseModel):
    kind: Literal["passage"] = "passage"
    passage: Passage


class Episode(BaseModel):
    """What a person concluded about an earlier incident. It proves nothing about this one."""

    id: UUID
    run_id: UUID
    report_version: int
    service: str
    as_of: datetime
    title: str
    symptoms: str
    cause: str
    outcome: str
    caveats: str


class Episodes(BaseModel):
    kind: Literal["episodes"] = "episodes"
    path: Literal["hybrid", "lexical_only", "by_id"]
    episodes: list[Episode]


Data = Annotated[
    LogSummary
    | LogRecords
    | MetricSeries
    | Comparison
    | Changes
    | ChangeDiff
    | Passages
    | PassageText
    | Episodes,
    Field(discriminator="kind"),
]


class ResultStatus(StrEnum):
    OK = "ok"
    EMPTY = "empty"  # the source was recording and nothing matched
    UNAVAILABLE = "unavailable"  # the source was not recording, so nothing can be concluded
    ERROR = "error"


class Gap(BaseModel):
    start: datetime
    end: datetime
    reason: str


class ToolResult(BaseModel):
    schema_version: Literal["1"] = "1"
    status: ResultStatus
    data: Data | None = None
    gaps: list[Gap] = Field(default=[], description="Times inside the window with no recording.")
    source_ids: list[str] = []
    truncated: bool = False
    next_cursor: str | None = None
    notes: list[str] = []
    error_code: str | None = None


class EvidenceClass(StrEnum):
    OBSERVATION = "observation"
    CHANGE = "change"
    GUIDANCE = "guidance"
    HISTORICAL = "historical"
    OPERATOR = "operator"


def failure(code: str) -> ToolResult:
    return ToolResult(status=ResultStatus.ERROR, error_code=code)


TOOL_REQUESTS: dict[str, type[Request]] = {
    "summarize_logs": SummarizeLogs,
    "search_logs": SearchLogs,
    "get_metric_series": GetMetricSeries,
    "compare_windows": CompareWindows,
    "list_changes": ListChanges,
    "get_change_diff": GetChangeDiff,
    "search_docs": SearchDocs,
    "get_passage": GetPassage,
    "search_reviewed_incidents": SearchReviewedIncidents,
    "get_episode": GetEpisode,
}


def evidence_class(tool: str) -> EvidenceClass:
    if tool in {"list_changes", "get_change_diff"}:
        return EvidenceClass.CHANGE
    if tool in {"search_docs", "get_passage"}:
        return EvidenceClass.GUIDANCE
    if tool in {"search_reviewed_incidents", "get_episode"}:
        return EvidenceClass.HISTORICAL
    return EvidenceClass.OBSERVATION


def normalized(request: Request) -> dict[str, Any]:
    return request.model_dump(mode="json", exclude_none=True)
