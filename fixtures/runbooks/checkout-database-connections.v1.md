---
id: checkout-database-connections
title: Checkout database connections
version: 1
owner: payments-platform
service: checkout-api
environment: production
effective_from: 2025-06-01T00:00:00Z
---
# Checkout database connections

## Symptoms

Requests fail with `DB_POOL_TIMEOUT` when no connection becomes free in time.

## Response

1. Restart the affected instances one at a time.
2. Page the database owner if errors continue.
