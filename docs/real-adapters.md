# Connecting real systems

**Nothing here has been built.** The app reads synthetic data only. This describes how a real source would fit, with AWS as the example.

An adapter answers the same typed requests as `adapters/simulated.py` and returns the same `ToolResult`. The graph, checks and screens then stay as they are.

| Tool | AWS source | Mapping |
|---|---|---|
| `summarize_logs`, `search_logs` | CloudWatch Logs Insights | One log group per service. Read level, error code and revision from JSON fields. Count with `stats count()` over the full window before reading examples |
| `get_metric_series`, `compare_windows` | CloudWatch `GetMetricData` | Map each metric to a namespace, name, dimensions and unit. Never average percentiles |
| `list_changes`, `get_change_diff` | CodeDeploy, AppConfig, CloudTrail | One change per deployment or configuration version. The diff compares two versions |
| `search_docs` | Not needed | Load your own runbooks with `ingest` |

## Rules an adapter has to keep

- **No data is not zero.** If a source was not recording, return `unavailable` with the gap.
- **Time:** request and return UTC. Keep the time of the event and the time it was received.
- **Paging:** follow `nextToken` up to a limit, and set `truncated` when you stop.
- **Limits:** CloudWatch allows few Insights queries at once. Retry with a growing delay, within the tool's own time limit.
- **Repeatable:** save what was read. A live source changes, and an old report must still match its evidence.
- **Secrets:** remove them before anything is stored or sent to a model.

## Access

Give the evidence server a role that can only read, limited to the named log groups. CloudWatch metrics cannot be limited by resource, so use a separate account where that matters.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["logs:StartQuery", "logs:FilterLogEvents"],
      "Resource": "arn:aws:logs:REGION:ACCOUNT:log-group:/app/checkout-api:*"
    },
    {
      "Effect": "Allow",
      "Action": ["logs:GetQueryResults", "cloudwatch:GetMetricData"],
      "Resource": "*"
    }
  ]
}
```

Do not give it any permission to write. Recovery actions on real systems are outside this project, and `carry_out` can only write to the simulation.
