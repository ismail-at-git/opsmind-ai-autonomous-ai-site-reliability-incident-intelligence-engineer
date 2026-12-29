---
id: missing-telemetry
title: Missing logs or metrics
version: 1
owner: platform
effective_from: 2025-02-01T00:00:00Z
---
# Missing logs or metrics

## How to recognise it

A collector that restarts leaves a gap. During a gap there are no records at all, not even routine
ones. A quiet service still writes routine records.

## What to do

1. Mark the period as unknown. Do not count it as healthy.
2. Look for a second source, such as the callers of the service.
3. Records that arrive late are ordered by the time they happened, not by the time they arrived.
4. State the gap in the report and lower your confidence.
