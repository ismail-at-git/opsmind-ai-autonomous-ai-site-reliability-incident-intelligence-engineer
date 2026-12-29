# Operations

The app has been run only on one Windows computer. The section about shared servers is guidance that has not been tested.

## Back up

```powershell
docker compose exec -T db pg_dump -U postgres -Fc -f /tmp/opsmind.dump opsmind
docker compose cp db:/tmp/opsmind.dump ./opsmind.dump
```

The file contains all incidents, reports and password hashes. Keep it private and outside Git. `.env` is not in it, so save that separately and safely.

## Restore

This **replaces** the current database. Try it on another copy first.

```powershell
docker compose stop api worker
docker compose cp ./opsmind.dump db:/tmp/opsmind.dump
docker compose exec -T db pg_restore -U postgres -d opsmind --clean --if-exists --exit-on-error /tmp/opsmind.dump
docker compose up -d --wait
```

A run that was waiting for approval continues to wait, and its change is made at most once. `tests/smoke/backup_restore.py` rehearses this on a throwaway copy.

Targets, not promises: lose at most one day of data with a daily backup, and be back within an hour.

## Upgrade and go back

1. Back up.
2. `docker compose up -d --build --wait` applies new migrations first.
3. To go back, restore the backup and start the older version of the code. Migrations are not reversed, because that would delete decisions.

## Watch

Logs are JSON, one object per line: `docker compose logs api worker`. Search for the `request_id` that an error message shows, or for a `run_id`.

| Sign | Likely meaning |
|---|---|
| Runs stay queued | The worker is stopped, or one run is taking long. There is one worker |
| Many "lost the lease" warnings | The computer or the database is overloaded |
| Runs end with `rate_limited` | The AI plan's limit. Wait, or use another plan |
| Runs end with `timeout` | The AI is slow. The report still contains what was found |

## How long data stays

Nothing is deleted automatically. For real use, decide this first. Suggested: runs, evidence and model calls 90 days, sessions and failed sign-ins 30 days, audit events and decisions one year. Withdrawing a reviewed incident hides it from later investigations at once, but keeps the row for the audit.

## On a shared server

Before other people can reach it:

- put a reverse proxy with TLS in front, and set `OPSMIND_ENV=shared` so that cookies need HTTPS;
- take passwords and keys from a secret manager instead of `.env`;
- allow the worker to reach only the AI provider;
- use a managed PostgreSQL with the `vector` extension and its own backups;
- alert on the age of the oldest queued job, failed runs and token use;
- connect your organisation's sign-in instead of local passwords;
- check the AI provider's data terms.

## Where it gets slow first

1. **The AI provider:** most of a run is waiting for it. More workers help only if your plan allows more calls.
2. **Reranking on the CPU:** move it to its own process with more cores.
3. **Database connections:** each API and worker process has its own pool.
4. **Old events and evidence:** delete or archive by age.

Do not add servers before you have measured which of these it is.
