# ADR 0002: Run the API and worker in Linux containers on Windows

- **Status:** accepted; verified for the API, not yet for the worker
- **Date:** 2026-12-29

## Context

The worker needs async PostgreSQL access and must launch an MCP server as a child process. On Windows these conflict:

- Psycopg's async mode [does not support](https://www.psycopg.org/psycopg3/docs/advanced/async.html) `ProactorEventLoop`, the Windows default.
- `SelectorEventLoop`, the usual workaround, [cannot launch subprocesses](https://docs.python.org/3.12/library/asyncio-platforms.html) on Windows.

## Decision

Run the API and worker in Linux containers through Docker Desktop. Use native Windows for editing, linting, type checks and unit tests.

## Alternatives

- **Native Windows processes:** would need separate event loops or threads only to support one operating system.
- **Developing inside WSL:** works, but adds a second environment to learn and maintain.

## Consequences

- Development and deployment use the same operating system family.
- Docker Desktop is required to run the application, and it needs memory on a 16 GB machine.
- Integration tests also run against containers.
