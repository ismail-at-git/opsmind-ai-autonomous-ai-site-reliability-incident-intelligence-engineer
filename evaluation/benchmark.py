"""Measures how often the real AI finds the right cause, and writes an honest report.

Unseen incidents are investigated three times, known ones once, in a throwaway copy of the app. Each result is saved at
once, so after a free limit you run the same command again and it continues.

Run:    uv run python evaluation/benchmark.py
Report: uv run python evaluation/benchmark.py --report
"""

import argparse
import importlib.util
import json
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from math import sqrt
from pathlib import Path
from typing import Any

import httpx2
from incidents import ANSWERS, SNAPSHOTS, Answer

HERE = Path(__file__).parent
RESULTS = HERE / "results"
SETTINGS = {"profile": "roles", "search_mode": "hybrid", "rerank": True, "memory": True}

CORRECT, UNSURE, WRONG, UNFINISHED, CHECK = (
    "correct", "unsure", "confidently wrong", "unfinished", "needs a person",
)  # fmt: skip


def _live() -> Any:
    spec = importlib.util.spec_from_file_location(
        "investigate", HERE.parent / "tests/live/investigate.py"
    )
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.PROJECT, module.PORT = "opsmind-bench", "8012"
    module.BASE = "http://127.0.0.1:8012"
    return module


def names_the_cause(hypothesis: dict[str, Any], answer: Answer) -> bool | None:
    """Whether a hypothesis is the right cause. None: a person has to read it."""
    text = f"{hypothesis['title']} {hypothesis['mechanism']}".lower()
    named = hypothesis["change_id"]
    if answer.words is None:
        return False
    if named != answer.change and not (named is None and str(answer.change) in text):
        return False
    if all(re.search(word, text) for word in answer.words):
        return True
    # The right change may be described in other words. Without a change, the cause was not named.
    return None if answer.change else False


def score(run: dict[str, Any], answer: Answer) -> str:
    report = run["report"]
    if run["status"] not in {"completed", "waiting_approval"} or report is None:
        return UNFINISHED
    if report["diagnosis"] == "inconclusive":
        return CORRECT if answer.words is None else UNSURE
    right = names_the_cause(report["hypotheses"][0], answer)
    return {True: CORRECT, False: WRONG, None: CHECK}[right]


def interval(hits: int, total: int) -> str:
    """The 95 percent Wilson interval."""
    if not total:
        return "no data"
    z, p = 1.96, hits / total
    middle = (p + z * z / (2 * total)) / (1 + z * z / total)
    half = z * sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return f"{max(0.0, middle - half):.0%} to {min(1.0, middle + half):.0%}"


def wanted_runs(code: str, unseen: int) -> int:
    """Known incidents only have to show that nothing broke, so one run each is enough."""
    return 1 if ANSWERS[code].known else unseen


def load(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _share(name: str, hits: int, total: int) -> str:
    share = f"{hits / total:.0%}" if total else "-"
    return f"| {name} | {hits} of {total} | {share} | {interval(hits, total)} |"


def summarize(runs: Sequence[dict[str, Any]], wanted: int) -> list[str]:
    scored = [(run, ANSWERS[run["code"]], score(run, ANSWERS[run["code"]])) for run in runs]
    rows = []
    groups = (
        ("Unseen incidents: the fair score", False),
        ("Known incidents: seen while building or improving the app", True),
    )
    for title, known in groups:
        part = [item for item in scored if item[1].known is known]
        done = [item for item in part if item[2] != UNFINISHED]
        clear = [item for item in done if item[1].words is not None]
        unclear = [item for item in done if item[1].words is None]
        rows += [
            f"## {title}", "", "| Measure | Runs | Share | 95% range |", "|---|---|---|---|",
            _share("Finished", len(done), len(part)),
            _share("Correct, of finished", sum(i[2] == CORRECT for i in done), len(done)),
            _share("Right cause, when it can be known", sum(i[2] == CORRECT for i in clear),
                   len(clear)),
            _share("Said it cannot tell, when it cannot", sum(i[2] == CORRECT for i in unclear),
                   len(unclear)),
            _share("Confidently wrong, of finished", sum(i[2] == WRONG for i in done), len(done)),
            "",
        ]  # fmt: skip
        if odd := sum(i[2] == CHECK for i in done):
            rows += [f"{odd} runs name the right change in unexpected words. Read them.", ""]
    rows += [
        "## Per incident",
        "",
        "| Incident | What is really wrong | Results |",
        "|---|---|---|",
    ]
    for code, answer in ANSWERS.items():
        count = Counter(result for run, _, result in scored if run["code"] == code)
        text = ", ".join(f"{n} {name}" for name, n in count.most_common()) or "not run yet"
        rows.append(f"| {code} | {answer.truth} | {text} |")
    leads = [
        names_the_cause(run["report"]["hypotheses"][0], answer) is True
        for run, answer, result in scored
        if result == UNSURE and run["report"]["hypotheses"]
    ]
    seconds = sorted(run["seconds"] for run, _, result in scored if result != UNFINISHED)
    rows += ["", f"In {sum(leads)} of the {len(leads)} unsure runs the leading idea was right."]
    if seconds:
        rows.append(f"Half of the finished runs took {seconds[len(seconds) // 2]} seconds or less.")
    done = Counter(run["code"] for run in runs)
    missing = sum(max(0, wanted_runs(code, wanted) - done[code]) for code in ANSWERS)
    rows.append(f"{missing} planned runs are still open." if missing > 0 else "All runs are done.")
    return rows


def write_report(path: Path, wanted: int) -> None:
    runs = load(path)
    text = "\n".join([
        f"# Accuracy of {path.stem}", "",
        "Written by `evaluation/benchmark.py`. The incidents are synthetic. Repeated runs of one "
        "incident resemble each other, so the real uncertainty is larger than the ranges say.", "",
        *summarize(runs, wanted), "",
    ])  # fmt: skip
    path.with_suffix(".md").write_text(text, encoding="utf-8", newline="\n")
    print(text)


def limited(result: dict[str, Any]) -> bool:
    return "rate_limited" in (result["run"]["stop_reason"] or "")


def _start(live: Any, email: str) -> None:
    live.compose("up", "-d", "--wait")
    live.compose("run", "--rm", "-T", "admin", "create-tenant", "--slug", "demo", "--name", "Demo")
    live.compose("run", "--rm", "-T", "admin", "seed", "--tenant", "demo")
    # The new incidents are only mounted here. They are not part of the application image.
    live.compose("run", "--rm", "-T", "-v", f"{SNAPSHOTS.resolve()}:/app/fixtures/snapshots:ro",
                 "admin", "seed", "--tenant", "demo")  # fmt: skip
    live.compose("run", "--rm", "-T", "admin", "ingest", "--tenant", "demo")
    live.compose("run", "--rm", "-T", "admin", "create-user", "--email", email, "--tenant", "demo",
                 "--role", "investigator", text=live.PASSWORD + "\n")  # fmt: skip


def measure(path: Path, wanted: int, minutes: float) -> bool:
    """Do the open runs. False if a limit of the AI plan stopped it."""
    count = Counter(run["code"] for run in load(path))
    todo = [
        code
        for turn in range(wanted)
        for code in sorted(ANSWERS, key=lambda code: ANSWERS[code].known)
        if count[code] <= turn < wanted_runs(code, wanted)
    ]
    if not todo:
        return True
    live, email = _live(), "bench@example.test"
    ends = time.monotonic() + minutes * 60
    try:
        _start(live, email)
        with httpx2.Client(base_url=live.BASE, timeout=20) as client:
            token = live.sign_in(client, email)["X-CSRF-Token"]
            for number, code in enumerate(todo, start=1):
                if time.monotonic() > ends:
                    print("The time for this session is over. Run it again to continue.")
                    return True
                result = live.investigate(client, token, code, SETTINGS)
                if limited(result):
                    print(f"{code}: limited. Waiting 70 seconds, then one more try.", flush=True)
                    time.sleep(70)
                    result = live.investigate(client, token, code, SETTINGS)
                    if limited(result):
                        print(f"The AI plan allows no more now. {result['events'][-1]['summary']}")
                        return False
                run = result["run"]
                record = {
                    "code": code, "at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "seconds": result["seconds"], "status": run["status"],
                    "stop_reason": run["stop_reason"],
                    "fingerprint": result["export"]["dataset"]["fingerprint"],
                    "report": result["report"],
                }  # fmt: skip
                with path.open("a", encoding="utf-8", newline="\n") as file:
                    file.write(json.dumps(record) + "\n")
                print(f"{number}/{len(todo)} {code}: {score(record, ANSWERS[code])}, "
                      f"{record['seconds']} s, {run['stop_reason'] or 'finished'}", flush=True)  # fmt: skip
        return True
    finally:
        live.compose("down", "-v")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="gemini-3.5-flash-lite", help="names the result file")
    parser.add_argument("--runs", type=int, default=3, help="runs per unseen incident")
    parser.add_argument("--minutes", type=float, default=60, help="start no new run after this")
    parser.add_argument("--label", default="", help="added to the name of the result file")
    parser.add_argument("--report", action="store_true", help="only write the report")
    options = parser.parse_args()
    RESULTS.mkdir(exist_ok=True)
    # Overrides .env, so the file name always tells which model answered.
    os.environ["OPSMIND_AI_MODEL"] = options.model
    path = RESULTS / f"{options.model}{options.label}.jsonl"
    finished = options.report or measure(path, options.runs, options.minutes)
    write_report(path, options.runs)
    return 0 if finished else 2


if __name__ == "__main__":
    sys.exit(main())
