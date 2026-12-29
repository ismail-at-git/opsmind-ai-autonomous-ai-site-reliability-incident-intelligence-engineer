# ADR 0003: Separate database roles for migrations and runtime

- **Status:** accepted, verified by integration tests
- **Date:** 2026-12-29

## Context

The API will handle untrusted text and tenant data. A mistake in it should not be able to change the schema or bypass row-level security.

## Decision

- `opsmind_owner` owns the `opsmind` schema and runs migrations in a one-off container.
- `opsmind_app` runs the API and gets access table by table, inside migrations.
- The superuser is used only by `deploy/postgres/setup.sql`, which runs before the migrations on every start.
- Each container receives only the credentials it needs.

## Alternatives

- **One role for everything:** simpler, but table owners bypass row-level security by default.
- **`ALTER DEFAULT PRIVILEGES`:** less typing, but every new table, including audit tables, would be open to the API automatically.

## Consequences

- Every migration that adds a table must also grant access. Forgetting causes a visible permission error, not a silent exposure.
- The owner is not a superuser, so `setup.sql` installs `pgvector`: this image does not mark the extension as trusted.
- Worker, tool-reader and checkpoint roles are added in the phases that use them.
