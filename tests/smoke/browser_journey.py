"""Follows an incident in a real browser from the report to the approved simulated change.

The AI is a script (tests/integration/scripted.py). Everything else is the real application.

Uses its own Compose project and port, so the development database is not touched.
Needs the search models: docker compose run --rm models
Run: uv run --group smoke python tests/smoke/browser_journey.py
"""

import os
import secrets
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

PROJECT = "opsmind-smoke"
PORT = "8010"
BASE = f"http://127.0.0.1:{PORT}"
PASSWORD = secrets.token_urlsafe(16)
SCREENSHOTS = Path("test-results")
FILES = ["-f", "compose.yaml", "-f", "tests/smoke/compose.models.yaml",
         "-f", "tests/smoke/compose.scripted.yaml"]  # fmt: skip


def compose(*arguments: str, text: str | None = None) -> str:
    done = subprocess.run(  # noqa: S603
        ["docker", "compose", *FILES, "-p", PROJECT, *arguments],  # noqa: S607
        # The key is a placeholder: the scripted worker never contacts a provider.
        env={
            **os.environ,
            "OPSMIND_PORT": PORT,
            "OPSMIND_WORKER_LEASE_SECONDS": "9",
            "OPSMIND_AI_PROVIDER": "gemini",
            "OPSMIND_GEMINI_API_KEY": "placeholder",
            "OPSMIND_CLAUDE_API_KEY": "",
        },
        input=text,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
    )
    if done.returncode:
        raise RuntimeError(f"docker compose {arguments[0]} failed:\n{done.stderr[-2000:]}")
    return done.stdout


def create_account(email: str, role: str) -> None:
    compose(
        "run", "--rm", "-T", "admin", "create-user", "--email", email,
        "--tenant", "demo", "--role", role, text=PASSWORD + "\n",
    )  # fmt: skip


def sign_in(page: Page, email: str) -> None:
    page.goto(BASE)
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_text(email)).to_be_visible()


def run_in(page: Page) -> str:
    link = page.get_by_role("link", name="Download as Markdown").first.get_attribute("href")
    return (link or "").split("/")[-2]


def sign_out(page: Page) -> None:
    page.get_by_role("button", name="Sign out").click()
    expect(page.get_by_label("Password")).to_be_visible()


def approval(page: Page) -> None:
    """Investigate, restart the worker during the wait, approve as someone else, remember it."""
    page.get_by_role("button", name="Investigate with AI").click()
    waiting = page.locator(".status.waiting_approval")
    expect(waiting).to_be_visible(timeout=60_000)
    expect(page.get_by_text("You started this investigation").or_(
        page.get_by_text("Someone with the approver role has to decide.")
    )).to_be_visible()  # fmt: skip
    page.locator(".findings .claims a").first.click()
    expect(page.locator("details[open] .result.ok").first).to_be_visible()
    page.screenshot(path=SCREENSHOTS / "waiting.png", full_page=True)
    address = page.url.split("#")[0]
    compose("restart", "worker")
    page.goto(address)
    expect(waiting).to_be_visible()
    sign_out(page)

    sign_in(page, "approver@example.test")
    page.get_by_role("link", name="Approvals").click()
    page.get_by_label("Comment").fill("The old value is known to be safe.")
    page.screenshot(path=SCREENSHOTS / "approvals.png", full_page=True)
    page.get_by_role("button", name="Approve the simulated change").click()
    expect(page.get_by_text("The simulated service improved")).to_be_visible(timeout=30_000)

    page.goto(address)
    expect(page.get_by_text("Report version 2, final.")).to_be_visible()
    with page.expect_download() as download:
        page.get_by_role("link", name="Download as Markdown").click()
    text = Path(download.value.path()).read_text(encoding="utf-8")
    if "observed improvement" not in text or "SHA-256" not in text:
        raise AssertionError("the downloaded report is incomplete")
    exported = page.request.get(f"{BASE}/api/v1/runs/{run_in(page)}/export").json()
    if (
        exported["timing"]["waiting_for_approval"] <= 0
        or exported["proposal"]["outcome"] != "applied"
    ):
        raise AssertionError("the exported run is incomplete")
    page.get_by_text("Review this and remember it").click()
    page.get_by_role("button", name="Save the reviewed incident").click()
    page.get_by_role("link", name="See reviewed incidents").click()
    expect(page.get_by_text("Reviewed by")).to_be_visible()
    page.screenshot(path=SCREENSHOTS / "memory.png", full_page=True)
    page.goto(address)
    page.wait_for_timeout(500)
    page.screenshot(path=SCREENSHOTS / "report.png", full_page=True)
    sign_out(page)
    sign_in(page, "investigator@example.test")


def journey(page: Page) -> None:
    problems: list[str] = []
    page.on("pageerror", lambda error: problems.append(str(error)))

    sign_in(page, "investigator@example.test")
    expect(page.get_by_text("No incidents yet")).to_be_visible()
    page.get_by_role("link", name="New incident").click()
    page.get_by_label("Synthetic dataset").select_option(label="SIM-7F3A: checkout-api")
    page.get_by_label("Title").fill("API returns 500s")
    page.get_by_label("What is happening?").fill("Latency increased. Customers get errors.")
    page.screenshot(path=SCREENSHOTS / "new-incident.png")
    page.get_by_role("button", name="Create incident").click()
    expect(page.get_by_role("heading", name="API returns 500s")).to_be_visible()

    page.get_by_role("button", name="Run queue check").click()
    expect(page.get_by_text("Read the incident for service checkout-api.")).to_be_visible(
        timeout=10_000
    )
    compose("kill", "-s", "SIGKILL", "worker")
    page.reload()
    expect(page.get_by_text("▶ Running")).to_be_visible()
    compose("up", "-d", "--no-deps", "worker")
    # The dead worker's lease has to expire first, which takes up to 9 seconds.
    expect(page.get_by_text("A worker resumed this run (attempt 2).")).to_be_visible(timeout=20_000)
    expect(page.get_by_text("✓ Completed")).to_be_visible(timeout=15_000)
    expect(page.get_by_text("Read the incident for service checkout-api.")).to_have_count(1)
    page.screenshot(path=SCREENSHOTS / "incident.png", full_page=True)

    page.get_by_role("button", name="Collect evidence").click()
    expect(page.get_by_text("Evidence collection")).to_be_visible()
    expect(page.locator(".status.completed")).to_have_count(2, timeout=30_000)
    page.get_by_text("get change diff").last.click()
    expect(page.get_by_role("cell", name="db.pool.max_connections")).to_be_visible()
    page.get_by_text("summarize logs: checkout-api").click()
    expect(page.get_by_role("cell", name="DB_POOL_TIMEOUT")).to_be_visible()
    page.get_by_text("search docs").last.click()
    expect(page.get_by_text("Searched by meaning and by words, then reranked.")).to_be_visible()
    expect(page.get_by_text("checkout-database-connections v2, lines").first).to_be_visible()
    page.screenshot(path=SCREENSHOTS / "evidence.png", full_page=True)

    approval(page)

    page.get_by_role("link", name="System status").click()
    expect(page.get_by_text("8 runbooks, indexed")).to_be_visible()
    page.screenshot(path=SCREENSHOTS / "status.png", full_page=True)

    page.get_by_role("link", name="Command center").click()
    expect(page.get_by_role("heading", name="Command center")).to_be_visible()
    expect(page.get_by_text("✓ Completed")).to_be_visible()
    page.screenshot(path=SCREENSHOTS / "command-center.png")
    sign_out(page)

    sign_in(page, "viewer@example.test")
    expect(page.get_by_role("link", name="API returns 500s")).to_be_visible()
    expect(page.get_by_role("link", name="New incident")).to_have_count(0)
    page.get_by_role("link", name="Approvals").click()
    expect(page.get_by_text("✓ Approved and applied.")).to_be_visible()
    if problems:
        raise AssertionError(problems)


def main() -> int:
    SCREENSHOTS.mkdir(exist_ok=True)
    try:
        compose("up", "-d", "--build", "--wait")
        compose("run", "--rm", "-T", "admin", "create-tenant", "--slug", "demo",
                "--name", "Demo", "--service", "checkout-api")  # fmt: skip
        compose("run", "--rm", "-T", "admin", "seed", "--tenant", "demo")
        compose("run", "--rm", "-T", "admin", "ingest", "--tenant", "demo")
        create_account("investigator@example.test", "investigator")
        create_account("viewer@example.test", "viewer")
        create_account("approver@example.test", "approver")
        with sync_playwright() as playwright:
            # An installed browser, so nothing large is downloaded.
            channel = os.environ.get("SMOKE_BROWSER", "msedge")
            browser = playwright.chromium.launch(channel=channel)
            page = browser.new_page(viewport={"width": 1100, "height": 720})
            try:
                journey(page)
            except BaseException:
                page.screenshot(path=SCREENSHOTS / "failure.png")
                raise
            finally:
                browser.close()
        print("Browser journey passed.")
        return 0
    finally:
        # Deletes only this project's containers and its throwaway volume.
        compose("down", "-v")


if __name__ == "__main__":
    sys.exit(main())
