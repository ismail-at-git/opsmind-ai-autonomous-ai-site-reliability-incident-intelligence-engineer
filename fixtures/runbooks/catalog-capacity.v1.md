---
id: catalog-capacity
title: Catalog capacity
version: 1
owner: storefront
service: catalog-api
environment: production
effective_from: 2025-09-15T00:00:00Z
---
# Catalog capacity

## Symptoms

Catalog keeps waiting requests in a queue. When the queue is full it refuses new requests with
`REQUEST_QUEUE_FULL` and status 503. Response times usually rise first.

## What to check

1. Compare the request rate with the same hour on other days.
2. Compare processor use across all instances.
3. If a deployment happened shortly before, compare instances on the old and the new revision. If
   both fail at the same rate, the deployment does not explain the difference.
4. Check whether search-api is slow. Waiting for it also fills the queue.

## Add instances

Prerequisites: free capacity in the cluster and an approver.

Warning: add at most four instances at once. Each new instance fills its cache from the database.

1. Add two instances.
2. Wait until both report ready and their caches are warm, about three minutes.
3. Compare the queue depth with the value before the change.
4. Repeat once if needed. After that, reduce the incoming traffic instead.

## Reduce incoming traffic

Turn on the static product page for anonymous visitors. Signed-in customers are not affected.
