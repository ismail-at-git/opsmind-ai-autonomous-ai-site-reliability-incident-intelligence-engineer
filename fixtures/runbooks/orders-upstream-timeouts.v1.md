---
id: orders-upstream-timeouts
title: Orders and its dependencies
version: 1
owner: fulfilment
service: orders-api
environment: production
effective_from: 2025-11-01T00:00:00Z
---
# Orders and its dependencies

## Symptoms

Orders waits two seconds for inventory-api. After that it answers with `UPSTREAM_TIMEOUT` and
status 504.

## What to check

1. Read the latency and error rate of inventory-api for the same minutes.
2. Check that inventory-api was recording. Missing data does not mean that it was healthy.
3. Check whether orders-api changed: its revision, its HTTP client or `inventory.timeout_ms`.
4. If inventory-api was fast while orders-api timed out, look at the network between them.

## When the data is not enough

Do not choose the most recent change as the cause only because it is recent. Record what is
missing, who can provide it, and leave the cause open.
