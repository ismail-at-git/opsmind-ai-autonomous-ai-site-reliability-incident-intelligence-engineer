"""Rehearses the backup described in docs/operations.md while a run waits for approval.

It backs up a throwaway copy, deletes that copy, restores it, approves, and checks that the change
was made exactly once. Run: uv run python tests/smoke/backup_restore.py
"""

import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import browser_journey as smoke
import httpx2

smoke.PROJECT = "opsmind-restore"
smoke.PORT = "8012"
BASE = "http://127.0.0.1:8012"
BACKUP = "/tmp/opsmind.dump"  # noqa: S108 - inside the container
COPY = Path("test-results/opsmind.dump")


def client(email: str) -> tuple[httpx2.Client, dict[str, str]]:
    browser = httpx2.Client(base_url=f"{BASE}/api/v1", timeout=20)
    body = {"email": email, "password": smoke.PASSWORD}
    session = browser.post("/session", json=body, headers={"Origin": BASE})
    session.raise_for_status()
    return browser, {"Origin": BASE, "X-CSRF-Token": session.json()["csrf_token"]}


def post(who: tuple[httpx2.Client, dict[str, str]], path: str, body: object) -> dict[str, Any]:
    headers = {**who[1], "Idempotency-Key": str(uuid.uuid4())}
    response = who[0].post(path, json=body, headers=headers)
    response.raise_for_status()
    return dict(response.json())


def wait_for(who: tuple[httpx2.Client, dict[str, str]], run: str, status: str) -> dict[str, Any]:
    for _ in range(90):
        found = who[0].get(f"/runs/{run}").json()
        if found["status"] == status:
            return dict(found)
        time.sleep(1)
    raise AssertionError(f"the run is {found['status']}, not {status}")


def count(table: str) -> int:
    sql = f"SELECT count(*) FROM opsmind.{table}"
    return int(smoke.compose("exec", "-T", "db", "psql", "-U", "postgres", "-d", "opsmind",
                             "-tAc", sql))  # fmt: skip


def main() -> int:
    COPY.parent.mkdir(exist_ok=True)
    try:
        smoke.compose("up", "-d", "--build", "--wait")
        smoke.compose("run", "--rm", "-T", "admin", "create-tenant", "--slug", "demo")
        smoke.compose("run", "--rm", "-T", "admin", "seed", "--tenant", "demo")
        smoke.create_account("a@example.test", "investigator")
        smoke.create_account("b@example.test", "approver")
        analyst = client("a@example.test")
        data = next(d for d in analyst[0].get("/datasets").json() if d["code"] == "SIM-7F3A")
        incident = post(analyst, "/incidents", {
            "service_id": data["service_id"], "snapshot_id": data["id"], "title": "Rehearsal",
            "description": "Errors.", "reported_severity": "sev2",
            "window_start": data["window_start"], "window_end": data["window_end"],
        })  # fmt: skip
        run = post(analyst, f"/incidents/{incident['id']}/runs", {"kind": "investigation"})["id"]
        wait_for(analyst, run, "waiting_approval")
        before = analyst[0].get(f"/runs/{run}/evidence").json()

        smoke.compose("exec", "-T", "db", "pg_dump", "-U", "postgres", "-Fc", "-f", BACKUP,
                      "opsmind")  # fmt: skip
        smoke.compose("cp", f"db:{BACKUP}", str(COPY))
        smoke.compose("down", "-v")  # only this throwaway copy
        print("Backed up during the wait, then deleted the copy.")

        smoke.compose("up", "-d", "--wait", "db")
        smoke.compose("run", "--rm", "-T", "db-setup")
        smoke.compose("cp", str(COPY), f"db:{BACKUP}")
        smoke.compose("exec", "-T", "db", "pg_restore", "-U", "postgres", "-d", "opsmind",
                      "--clean", "--if-exists", "--exit-on-error", BACKUP)  # fmt: skip
        smoke.compose("up", "-d", "--wait")
        analyst, approver = client("a@example.test"), client("b@example.test")
        assert analyst[0].get(f"/runs/{run}").json()["status"] == "waiting_approval"
        assert analyst[0].get(f"/runs/{run}/evidence").json() == before
        proposal = analyst[0].get(f"/runs/{run}/proposal").json()
        decision = {
            "decision": "approved", "version": proposal["version"], "digest": proposal["digest"],
        }  # fmt: skip
        post(approver, f"/proposals/{proposal['id']}/decision", decision)
        result = wait_for(analyst, run, "completed")
        assert result["recovery"] == "observed_improvement"
        assert (count("overlays"), count("receipts")) == (1, 1)
        print("Restored, approved and applied exactly once:", json.dumps(result["recovery"]))
        return 0
    finally:
        smoke.compose("down", "-v")
        COPY.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
