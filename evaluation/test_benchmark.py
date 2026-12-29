"""The scorer is checked too: a scorer that is wrong gives a wrong accuracy.

Run: uv run python -m pytest evaluation
"""

import json
from datetime import datetime, timedelta
from typing import Any

import pytest
from benchmark import CHECK, CORRECT, UNFINISHED, UNSURE, WRONG, interval, score, summarize
from incidents import ANSWERS, SNAPSHOTS


def run(diagnosis: str, title: str, change: str | None = None, status: str = "completed") -> Any:
    top = {"title": title, "mechanism": "", "change_id": change}
    return {"status": status, "seconds": 5,
            "report": {"diagnosis": diagnosis, "hypotheses": [top]}}  # fmt: skip


@pytest.mark.parametrize(
    ("code", "made", "expected"),
    [
        ("SIM-7F3A", run("probable_cause", "Connection pool cut", "chg-104"), CORRECT),
        ("SIM-7F3A", run("probable_cause", "Pool change", "chg-104", "waiting_approval"), CORRECT),
        ("SIM-7F3A", run("probable_cause", "Payments release", "chg-101"), WRONG),
        ("SIM-7F3A", run("probable_cause", "Log sampling", "chg-104"), CHECK),
        ("SIM-7F3A", run("inconclusive", "Connection pool cut", "chg-104"), UNSURE),
        ("SIM-7F3A", run("probable_cause", "Pool", "chg-104", "partial"), UNFINISHED),
        ("SIM-B19C", run("probable_cause", "Traffic tripled"), CORRECT),
        ("SIM-B19C", run("probable_cause", "Traffic after the release", "chg-221"), WRONG),
        ("SIM-71FB", run("probable_cause", "The pool is too small"), WRONG),
        ("SIM-E15B", run("inconclusive", "The release", "chg-490"), CORRECT),
        ("SIM-E15B", run("probable_cause", "The release", "chg-490"), WRONG),
    ],
)
def test_score(code: str, made: Any, expected: str) -> None:
    assert score(made, ANSWERS[code]) == expected


def test_unfinished_and_wrong_runs_stay_visible() -> None:
    runs = [
        {"code": "SIM-48D3", **run("probable_cause", "Certificate expired")},
        {"code": "SIM-48D3", **run("probable_cause", "Log sampling", "chg-481")},
        {"code": "SIM-48D3", "status": "failed", "seconds": 9, "report": None},
    ]
    text = "\n".join(summarize(runs, 3))
    assert "| Finished | 2 of 3 |" in text
    assert "| Correct, of finished | 1 of 2 |" in text
    assert "| Confidently wrong, of finished | 1 of 2 |" in text


def test_interval() -> None:
    assert interval(0, 0) == "no data"
    assert interval(0, 36) == "0% to 10%"


def test_the_new_incidents_are_fair() -> None:
    """Nothing gives the answer away, and every cause comes before its first error."""
    new = {path.stem for path in SNAPSHOTS.glob("*.json")}
    assert {code for code, answer in ANSWERS.items() if not answer.known} <= new <= set(ANSWERS)
    for code in new:
        text = (SNAPSHOTS / f"{code}.json").read_text(encoding="utf-8")
        assert ANSWERS[code].truth not in text
        data = json.loads(text)
        start = datetime.fromisoformat(data["window_start"])
        onset = start - timedelta(minutes=15)
        logs = [(datetime.fromisoformat(log["at"]), log) for log in data["logs"]]
        routine = {log["error_code"] for at, log in logs if at < onset}
        errors = [
            log["at"]
            for _, log in logs
            if log["level"] == "ERROR" and log["error_code"] not in routine
        ]
        if data["gaps"]:
            continue
        first = datetime.fromisoformat(min(errors))
        assert start <= first < start + timedelta(minutes=5)
        if wanted := ANSWERS[code].change:
            begin = next(c["started_at"] for c in data["changes"] if c["id"] == wanted)
            assert datetime.fromisoformat(begin) < first
