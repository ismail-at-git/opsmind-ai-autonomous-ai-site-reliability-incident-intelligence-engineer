"""One line about each tool result, for the activity list."""

from opsmind.domain import evidence as e


def describe(tool: str, result: e.ToolResult) -> str:
    match result.status:
        case e.ResultStatus.ERROR:
            return f"{tool} failed: {result.error_code}."
        case e.ResultStatus.UNAVAILABLE if tool == "search_docs":
            return "search_docs: no runbook library has been indexed."
        case e.ResultStatus.UNAVAILABLE:
            return f"{tool}: this source was not recording, so nothing can be concluded."
        case e.ResultStatus.EMPTY if tool == "search_reviewed_incidents":
            return "No similar incident has been reviewed."
        case e.ResultStatus.EMPTY:
            return f"{tool}: the source was recording and nothing matched."
    match result.data:
        case e.LogSummary(total=total, groups=groups):
            errors = sum(group.count for group in groups if group.level == "ERROR")
            return f"Counted {total} log records, {errors} of them errors."
        case e.LogRecords(records=records, total_matches=total):
            return f"Read {len(records)} of {total} matching log records."
        case e.Comparison() as c if c.baseline and c.incident:
            before, after = c.baseline.median, c.incident.median
            return f"{c.metric}: median went from {before:g} to {after:g} {c.unit}."
        case e.MetricSeries(metric=metric, points=points):
            return f"Read {len(points)} values of {metric}."
        case e.Changes(changes=changes):
            return f"Found {len(changes)} deployments or configuration changes near the window."
        case e.ChangeDiff(change=change, entries=entries):
            return f"{change.id} altered {len(entries)} settings."
        case e.Passages(passages=passages, path=path, reranking_model=reranker):
            how = {
                "lexical_only": " by words only, because the search models are missing",
                "dense": " by meaning only",
                "hybrid": " by meaning and by words",
            }[path]
            order = "reranked" if reranker else "not reranked"
            return f"Found {len(passages)} runbook passages{how}, {order}."
        case e.Episodes(episodes=episodes):
            return f"Found {len(episodes)} earlier incidents that a person reviewed."
    return f"{tool} returned data."
