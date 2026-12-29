# Compatibility

Last checked: 2026-12-29 on Windows 11 Pro (build 26200), x86-64, 16 GB memory.

## Installed and tested

| Component | Version | Evidence |
|---|---|---|
| uv | 0.14.0 | Installs from the lockfile |
| Python | 3.12.16 | Runs the tests and `doctor` |
| pydantic / pydantic-settings | 2.14.4 / 2.16.4 | Unit tests |
| pytest, mypy, Ruff | 9.2.0, 2.4.1, 0.17.7 | Used for the checks |
| Docker Desktop / Engine / Compose | 4.103.0 / 29.10.2 / 5.8.1 | WSL 2 backend, limited to 6 GB |
| Database image | `pgvector/pgvector:0.8.7-pg16-bookworm` | Integration tests; digest in `deploy/postgres/Dockerfile` |
| Python and uv images | `python:3.12-slim-bookworm`, `uv:0.14.0` | Build and run the API; digests in `deploy/Dockerfile` |
| FastAPI / Starlette / Uvicorn | 0.168.1 / 1.10.0 / 0.57.0 | Health API |
| SQLAlchemy / Alembic / psycopg | 2.1.10 / 1.20.1 / 3.3.10 | Integration tests; psycopg also imports on Windows |
| httpx2 (tests only) | 2.18.1 | Required by Starlette's test client |
| Node.js image | 24.24.0 | Builds and tests the web interface; not installed on Windows |
| React / Vite / Vitest / TypeScript | see `web/package-lock.json` | TypeScript stays at 6.0 because typescript-eslint does not accept 6.1 or later |
| MCP SDK | 2.3.0 | Integration tests over stdio |
| argon2-cffi | 25.x | Sign-in tests |
| google-genai / anthropic SDKs | 3.9.x / 2.21.0 | Contract tests; Gemini also live, Claude not |
| sentence-transformers / torch | 6.3.0 / 2.15.0+cpu | Real-model tests; worker image only, not on Windows |
| `sentence-transformers/all-MiniLM-L6-v2` | `1110a243fdf4` | Apache-2.0, 87 MB, 384 dimensions, 256-token limit; checksum verified |
| `cross-encoder/ms-marco-MiniLM-L6-v2` | `233902d25c44` | Apache-2.0, 87 MB, 512-token limit; checksum verified |
| LangGraph / Postgres checkpointer | 1.3.3 / 3.3.0 | Investigation and approval tests |
| Playwright (smoke test only) | 1.66.0 | Drives the installed Microsoft Edge |

`uv.lock` and `web/package-lock.json` are the authority for exact versions and hashes.

## AI models

| Provider | Default model | Live test |
|---|---|---|
| Gemini | `gemini-3.5-flash-lite` (free tier) | Works. An investigation took 36 to 86 seconds |
| Gemini | `gemini-helium`, by setting `OPSMIND_AI_MODEL` | Works. 100 to 213 seconds, and 20 free requests per day |
| Claude | `claude-haiku-5-5` (paid) | Not tested |

## Known constraints

- **Smart App Control:** it is enforced on the tested machine and blocked uv's generated `python.exe`, `mypy.exe` and `opsmind.exe`. The README setup avoids those files. A future package with an unsigned or little-known binary could still be blocked.
- **Async PostgreSQL and subprocesses:** these conflict in native Windows Python. See [ADR 0002](adr/0002-linux-containers-on-windows.md).
- **Memory:** 16 GB is shared with the editor and browsers. Docker is limited to 6 GB in `.wslconfig`. The idle database and API use about 90 MB together.
