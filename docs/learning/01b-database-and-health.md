# Learning note 1b: database roles, migrations and health

## What they do

`compose.yaml` starts PostgreSQL, runs migrations once, then starts the API. The API reports whether it is alive and whether it is ready.

| Identity | Used by | Can do |
|---|---|---|
| `postgres` (superuser) | First start of an empty volume | Everything |
| `opsmind_owner` | `migrate` | Change the `opsmind` schema |
| `opsmind_app` | `api` | Only what a migration grants |

**Why not one database user?** A bug in the API would then be able to drop tables. With separate roles, PostgreSQL itself refuses.

## Walkthrough: the database stops

1. `GET /api/v1/health/live` still returns 200, because the process is running.
2. `GET /api/v1/health/ready` tries a real query and fails.
3. It returns 503 with `"database": "unavailable"` and `"database_schema": "unknown"`. It does not guess about the schema.
4. The database starts again. The next check opens a new connection and returns 200.

## Internals that matter

- **Schema check:** the API compares `alembic_version` in the database with the newest migration in its own image.
- **Migration lock:** `migrate` takes a PostgreSQL advisory lock, so two migrations cannot run at once.
- **One transaction:** if a migration fails, all its changes are rolled back.
- **No default privileges:** a new table is closed to the API until its migration grants access.

## A bug found by testing

Stopping the database worked, but *freezing* it (`docker compose pause db`) made the check hang for more than 8 seconds. `asyncio.timeout` cancels the driver call, then waits for the driver to clean up, which also needs the frozen database. The check now returns at its deadline and lets cleanup finish in the background. See `within_deadline` in `readiness.py`.

## Limits

- Passwords are in `.env` and visible through `docker inspect` to anyone who controls Docker on this machine. A shared deployment needs a secret manager.
- Changing a password in `.env` does not change it in an existing database.
- `ready` covers only the database. AI features do not exist yet.

## Interview questions

**Why are liveness and readiness separate?**
Liveness answers "should this process be restarted?" Readiness answers "should it receive traffic?" Restarting the API would not repair a database outage.

**Why not run migrations when the API starts?**
Every API copy would need schema-owner rights, and several copies could migrate at the same time.
