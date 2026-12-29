---
id: checkout-database-connections
title: Checkout database connections
version: 2
owner: payments-platform
service: checkout-api
environment: production
effective_from: 2026-02-01T00:00:00Z
---
# Checkout database connections

Checkout opens a fixed number of PostgreSQL connections per instance and shares them between
requests.

## Symptoms

- Log records with the error code `DB_POOL_TIMEOUT` and status 500.
- A rising `db_pool_wait_p95`, while the database itself may look idle.

## What to check

1. Compare the number of connections in use with the limit of each instance.
2. Compare failing and healthy instances. Look at their revision and configuration.
3. Compare the request rate with the same period before the incident. More traffic needs more
   connections, even when nothing was changed.
4. Look for slow queries that hold a connection for longer than usual.

These situations look alike in the error log. The error code alone does not say which one applies.

## Restore a previous setting

Prerequisites: the change ID, its previous value, and an approver who did not propose the change.

Warning: do not raise `db.pool.max_connections` above 60. All instances together must stay below
the limit of the database server.

1. Record the current value of `db.pool.max_connections` on every instance.
2. Restore the previous value on one instance.
3. Wait five minutes and compare that instance with the others.
4. Continue with the remaining instances, or put the value back if there was no improvement.

## After the change

Watch the error rate and the connection wait time for 15 minutes before closing the incident.
