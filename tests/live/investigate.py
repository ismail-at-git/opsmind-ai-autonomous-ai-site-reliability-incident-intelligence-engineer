"""Investigates the synthetic incidents with the real AI from .env and prints what it said.

It uses a throwaway copy of the app. It calls the AI provider, so it is never part of CI. The
results are printed as they are, including wrong ones: this measures the app, it does not pass it.

Run: uv run python tests/live/investigate.py [--keep] [--profile single] [SIM-7F3A ...]
"""

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx2

PROJECT, PORT = "opsmind-live", "8011"
BASE = f"http://127.0.0.1:{PORT}"
FILES = ["-f", "compose.yaml", "-f", "tests/smoke/compose.models.yaml"]
PASSWORD = secrets.token_urlsafe(16)
CODES = ["SIM-7F3A", "SIM-B19C", "SIM-E62D"]


def compose(*arguments: str, text: str | None = None) -> str:
    done = subprocess.run(  # noqa: S603
        ["docker", "compose", *FILES, "-p", PROJECT, *arguments],  # noqa: S607
        env={**os.environ, "OPSMIND_PORT": PORT},
        input=text, text=True, encoding="utf-8", capture_output=True, check=False,
    )  # fmt: skip
    if done.returncode:
        raise RuntimeError(f"docker compose {arguments[0]} failed:\n{done.stderr[-2000:]}")
    return done.stdout


def investigate(
    client: httpx2.Client, csrf: str, code: str, settings: dict[str, Any]
) -> dict[str, Any]:
    def post(path: str, body: object) -> dict[str, Any]:
        response = client.post(
            f"/api/v1{path}",
            json=body,
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": str(uuid.uuid4()), "Origin": BASE},
        )
        response.raise_for_status()
        return dict(response.json())

    data = next(d for d in client.get("/api/v1/datasets").json() if d["code"] == code)
    incident = post("/incidents", {
        "service_id": data["service_id"], "snapshot_id": data["id"], "title": "Incident report",
        "description": data["reported_symptoms"], "reported_severity": "sev2",
        "window_start": data["window_start"], "window_end": data["window_end"],
    })  # fmt: skip
    run = post(f"/incidents/{incident['id']}/runs", {"kind": "investigation", **settings})
    started = time.monotonic()
    while run["status"] in {"queued", "running"} and time.monotonic() - started < 900:
        time.sleep(2)
        run = client.get(f"/api/v1/runs/{run['id']}").json()
    report = client.get(f"/api/v1/runs/{run['id']}/report")
    return {
        "code": code,
        "seconds": round(time.monotonic() - started),
        "run": run,
        "events": client.get(f"/api/v1/runs/{run['id']}/events").json(),
        "report": report.json()["report"] if report.status_code == 200 else None,
        "export": client.get(f"/api/v1/runs/{run['id']}/export").json(),
    }


def sign_in(client: httpx2.Client, email: str) -> dict[str, str]:
    session = client.post(
        "/api/v1/session", json={"email": email, "password": PASSWORD}, headers={"Origin": BASE}
    )
    session.raise_for_status()
    return {"X-CSRF-Token": session.json()["csrf_token"], "Origin": BASE}


def approve(client: httpx2.Client, email: str, result: dict[str, Any]) -> None:
    """Restart the worker during the wait, approve as someone else, and read the final record."""
    run = f"/api/v1/runs/{result['run']['id']}"
    compose("restart", "worker")
    with httpx2.Client(base_url=BASE, timeout=20) as other:
        headers = {**sign_in(other, email), "Idempotency-Key": str(uuid.uuid4())}
        proposal = other.get(f"{run}/proposal").json()
        body = {"decision": "approved", "version": proposal["version"],
                "digest": proposal["digest"]}  # fmt: skip
        other.post(
            f"/api/v1/proposals/{proposal['id']}/decision", json=body, headers=headers
        ).raise_for_status()
    for _ in range(60):
        result["run"] = client.get(run).json()
        if result["run"]["status"] != "waiting_approval" and result["run"]["finished_at"]:
            break
        time.sleep(1)
    result["export"] = client.get(f"{run}/export").json()
    print(f"  approved after a restart: {result['run']['status']}, {result['run']['recovery']}")


def photograph(email: str, results: list[dict[str, Any]]) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.environ.get("SMOKE_BROWSER", "msedge"))
        page = browser.new_page(viewport={"width": 1100, "height": 900})
        page.goto(BASE)
        page.get_by_label("Email").fill(email)
        page.get_by_label("Password").fill(PASSWORD)
        page.get_by_role("button", name="Sign in").click()
        page.get_by_role("heading", name="Command center").wait_for()
        for result in results:
            page.goto(f"{BASE}/incidents/{result['run']['incident_id']}")
            page.get_by_role("heading", name="Evidence", exact=True).wait_for()
            page.wait_for_timeout(500)
            page.screenshot(path=f"test-results/live-{result['code']}.png", full_page=True)
        browser.close()


def show(result: dict[str, Any]) -> None:
    run, report = result["run"], result["report"]
    print(f"\n=== {result['code']}: {run['status']} in {result['seconds']} s, {run['stop_reason']}")
    for event in result["events"]:
        print(f"  {event['at'][11:19]} {event['component']}: {event['summary'][:220]}")
    if report is None:
        return
    print(f"  -> {report['diagnosis']}, {report['confidence']}, usage {report['usage']}")
    for h in report["hypotheses"]:
        print(f"  {h['label']} [{h['confidence']}] {h['title']} ({h['change_id']})")
        for reason in h["reasons"]:
            print(f"       not higher: {reason}")
        for c in h["claims"]:
            state = "ok" if not c["problems"] else "; ".join(c["problems"])
            print(
                f"     {c['relation'][:4]} {c['evidence']} {c['statement']} [{state}|{c['review']}]"
            )
    for item in report["recommendations"]:
        print(f"  do: {item['action']} {item['evidence']}")
    for warning in report["warnings"]:
        print(f"  warning: {warning}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("codes", nargs="*", default=CODES)
    parser.add_argument("--profile", default="roles", choices=["roles", "single"])
    parser.add_argument("--search", default="hybrid", choices=["hybrid", "dense"])
    parser.add_argument("--no-rerank", action="store_true")
    parser.add_argument("--no-memory", action="store_true")
    parser.add_argument("--photos", action="store_true", help="needs the smoke group")
    parser.add_argument("--approve", action="store_true", help="approve a proposed change")
    parser.add_argument("--keep", action="store_true", help="leave the copy running for reuse")
    options = parser.parse_args()
    settings = {
        "profile": options.profile, "search_mode": options.search,
        "rerank": not options.no_rerank, "memory": not options.no_memory,
    }  # fmt: skip
    email, approver = (f"{who}-{uuid.uuid4().hex[:6]}@example.test" for who in ("ana", "bo"))
    try:
        compose("up", "-d", "--build", "--wait")
        compose("run", "--rm", "-T", "admin", "create-tenant", "--slug", "demo", "--name", "Demo")
        compose("run", "--rm", "-T", "admin", "seed", "--tenant", "demo")
        compose("run", "--rm", "-T", "admin", "ingest", "--tenant", "demo")
        for person, role in ((email, "investigator"), (approver, "approver")):
            compose("run", "--rm", "-T", "admin", "create-user", "--email", person,
                    "--tenant", "demo", "--role", role, text=PASSWORD + "\n")  # fmt: skip
        results = []
        with httpx2.Client(base_url=BASE, timeout=20) as client:
            headers = sign_in(client, email)
            for code in options.codes:
                results.append(investigate(client, headers["X-CSRF-Token"], code, settings))
                show(results[-1])
                if options.approve and results[-1]["run"]["status"] == "waiting_approval":
                    approve(client, approver, results[-1])
        folder = Path("test-results")
        folder.mkdir(exist_ok=True)
        path = folder / f"live-{options.profile}.json"
        path.write_text(json.dumps(results, indent=1), encoding="utf-8")
        if options.photos:
            photograph(email, results)
        return 0
    finally:
        if not options.keep:
            compose("down", "-v")


if __name__ == "__main__":
    sys.exit(main())
