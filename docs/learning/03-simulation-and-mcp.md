# Learning note 3: simulated incidents and MCP evidence tools

## What they do

Three synthetic datasets hold the logs, metrics and changes that a monitoring system would have recorded. The worker reads them through six tools on a real MCP server and saves every answer as numbered evidence.

**Why MCP instead of calling Python functions directly?** The tools run in a separate process with their own read-only database login. A real monitoring system can replace the simulator behind the same tools.

## Walkthrough: one tool call

1. The worker creates a random *capability* for this run and stores its hash with the tenant, snapshot and allowed services.
2. It starts `python -m opsmind.tools.server` and passes the capability in the environment.
3. The server exchanges the capability for its scope. It never accepts a tenant or snapshot as an argument.
4. The worker calls `compare_windows` over stdin and stdout.
5. The database applies the limits again: the reader role sees one tenant and one snapshot.
6. The result and its event are saved in one transaction.

## Internals that matter

- **Four statuses:** `ok`, `empty` (recording, nothing found), `unavailable` (not recording) and `error`. Treating missing telemetry as "quiet" would lead to wrong conclusions.
- **Counts come first:** totals cover the whole window before any limit is applied.
- **Percentiles are not averaged:** the median of per-minute p95 values is shown and labelled as such.
- **Same question, same ID:** evidence IDs are derived from the run and the request.
- **Answers stay out:** `fixtures/generate.py` knows each cause, so it is excluded from the application image.
- The MCP SDK ignores unknown arguments by default. Each tool takes one strict model, so an extra field is refused.

## Limits

- The data is synthetic and much cleaner than real telemetry.
- Evidence collection asks a fixed list of questions. It does not decide anything.
- The capability lasts 15 minutes, which is long enough for current runs only.

## Interview questions

**Why check limits in both the broker and the server?**
The broker protects against a bad caller. The server and database still hold if the broker has a bug.

**How do the first two datasets differ?**
In one, errors come only from instances with a new setting while traffic is flat. In the other, traffic triples and old and new versions fail alike, so the nearby deployment is a distraction.
