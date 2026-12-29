# ADR 0001: Modular monolith

- **Status:** accepted, not yet built
- **Date:** 2026-12-29

## Context

One person must be able to run, understand and explain the whole system on one workstation. Investigations are slow, so they cannot run inside a web request.

## Decision

Use one Python package with two processes, an API and a worker. PostgreSQL is the only required persistent service, and it also holds the job queue. Domain code does not import FastAPI, SQLAlchemy, LangGraph, MCP or model SDKs.

## Alternatives

- **A service per agent:** adds network failures and deployments without a measured need.
- **Redis or Kafka for jobs:** adds another system to run. PostgreSQL can commit a run and its job in one transaction.

## Consequences

- Setup, debugging and transactions stay simple.
- Module boundaries depend on discipline and tests, because no network enforces them.
- The worker can be scaled separately later if measurements justify it.
