# Compatibility

Last checked: 2026-12-29 on Windows 11 Pro (build 26200), x86-64, 16 GB memory.

## Installed and tested

| Component | Version | Evidence |
|---|---|---|
| uv | 0.14.0 | Installs from the lockfile |
| Python | 3.12.16 | Runs the tests and `doctor` |
| pydantic / pydantic-settings | 2.14.4 / 2.16.4 | Unit tests |
| pytest, mypy, Ruff | 9.2.0, 2.4.1, 0.17.7 | Used for the checks |

`uv.lock` is the authority for exact versions and hashes.

## Resolved but not installed or tested

The planned Python stack resolves together for both Windows and Linux x86-64 on Python 3.12, using binary wheels, CPU-only torch and releases from before 2026-12-15. This shows that the declared requirements agree. It does not show that the packages work together.

| Component | Resolved version |
|---|---|
| FastAPI / Starlette / Uvicorn | 0.168.1 / 1.10.0 / 0.57.0 |
| SQLAlchemy / Alembic / psycopg | 2.1.10 / 1.20.1 / 3.3.10 |
| pgvector (Python) | 0.5.1 |
| LangGraph / Postgres checkpointer | 1.3.3 / 3.3.0 |
| MCP SDK | 2.3.0 |
| Anthropic / Ollama SDKs | 2.21.0 / 0.6.5 |
| sentence-transformers / transformers / torch | 6.3.0 / 5.27.1 / 2.15.0+cpu |

## Planned, from official registries

| Component | Pin | Notes |
|---|---|---|
| Database image | `pgvector/pgvector:0.8.7-pg16-bookworm` | `sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f`, about 155 MB, amd64 and arm64 |
| Embedding model | `sentence-transformers/all-MiniLM-L6-v2` | Revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`, Apache-2.0, 87 MB, 384 dimensions, 256-token limit |
| Reranker | `cross-encoder/ms-marco-MiniLM-L6-v2` | Revision `233902d25c440f23af6f7d6e94d2946bac0bee0a`, Apache-2.0, 87 MB, 512-token limit |
| Hosted model | `claude-sonnet-5-6` | Structured outputs are documented as supported; not called yet |
| Node.js | 24 LTS | Not installed |
| TypeScript | 6.0.3 | typescript-eslint 8.79 does not accept 6.1 or later |

## Known constraints

- **Smart App Control:** it is enforced on the tested machine and blocked uv's generated `python.exe`, `mypy.exe` and `opsmind.exe`. The README setup avoids those files. A future package with an unsigned or little-known binary could still be blocked.
- **Async PostgreSQL and subprocesses:** these conflict in native Windows Python. See [ADR 0002](adr/0002-linux-containers-on-windows.md).
- **Memory:** 16 GB is shared with the editor and browsers. Docker's limit still has to be chosen and measured.
