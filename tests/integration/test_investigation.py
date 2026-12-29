"""The whole investigation with real tools and database, and scripted answers instead of an AI."""

import asyncio
from typing import Any

import pytest
from sqlalchemy import create_engine, text

from conftest import MigratedDatabase, NewPerson, Person, sql
from opsmind.api.capabilities import AiStatus
from opsmind.domain import evidence as e
from opsmind.domain.investigation import (
    AnalysisAnswer,
    HypothesisAnswer,
)
from opsmind.models import gateway as g
from opsmind.persistence import investigations as store
from opsmind.persistence.jobs import JobQueue
from opsmind.tools.broker import MAX_CALLS, ToolBroker
from opsmind.worker import loop
from scripted import ScriptedProvider, analyse, claim, unsure
from test_runs import claimed, events, with_queue


def start(
    person: Person, profile: str = "roles", code: str = "SIM-7F3A", kind: str = "investigation",
    settings: dict[str, object] | None = None,
) -> str:  # fmt: skip
    data = next(item for item in person.get("/datasets").json() if item["code"] == code)
    body = person.incident(
        service_id=data["service_id"], snapshot_id=data["id"],
        window_start=data["window_start"], window_end=data["window_end"],
    )  # fmt: skip
    incident = person.post("/incidents", body).json()["id"]
    run = person.post(
        f"/incidents/{incident}/runs", {"kind": kind, "profile": profile, **(settings or {})}
    )
    assert run.status_code == 202, run.text
    return str(run.json()["id"])


def work(database: MigratedDatabase, provider: ScriptedProvider | None) -> None:
    async def scenario(queue: JobQueue) -> None:
        handlers = loop.handlers(database.reader_url, None, g.ModelGateway(provider))
        await loop.run_job(queue, await claimed(queue), asyncio.Event(), handlers)

    with_queue(database, scenario)


def investigate(
    person: Person, database: MigratedDatabase, provider: ScriptedProvider, profile: str = "roles"
) -> tuple[dict[str, Any], dict[str, Any]]:
    run = start(person, profile)
    work(database, provider)
    result = person.get(f"/runs/{run}").json()
    report = person.get(f"/runs/{run}/report")
    assert report.status_code == 200, (result, events(person, run))
    return result, report.json()["report"]


def test_a_supported_cause_is_reported_with_its_evidence(
    analyst: Person, database: MigratedDatabase
) -> None:
    provider = ScriptedProvider()
    run, report = investigate(analyst, database, provider)

    assert (run["status"], run["diagnosis"]) == ("waiting_approval", "probable_cause")
    assert report["confidence"] == "supported_probable"
    assert provider.asked == ["plan", "analysis", "review", "advice"]
    assert report["usage"] == {
        "calls": 4, "unknown_calls": 0, "input_tokens": 400, "output_tokens": 200,
        "models": ["test-only script-1"],
    }  # fmt: skip
    labels = {f"E{item['number']}" for item in analyst.get(f"/runs/{run['id']}/evidence").json()}
    claims = report["impact"] + report["hypotheses"][0]["claims"]
    assert {claim["evidence"] for claim in claims} <= labels
    assert not any(claim["problems"] for claim in claims)
    search = analyst.get(f"/runs/{run['id']}/evidence").json()[-1]
    assert search["tool"] == "search_docs"
    assert search["request"]["query"] == "DB_POOL_TIMEOUT Smaller pool"
    # Advice that names evidence which does not exist is left out, and that is said.
    assert len(report["recommendations"]) == 1
    assert any("Left out 1" in warning for warning in report["warnings"])
    assert any("'orders-api' is outside" in warning for warning in report["warnings"])


def test_one_follow_up_round_and_then_it_stops(analyst: Person, database: MigratedDatabase) -> None:
    provider = ScriptedProvider(analysis=unsure)
    run, report = investigate(analyst, database, provider)

    assert (run["status"], run["diagnosis"], report["rounds"]) == ("completed", "inconclusive", 2)
    assert provider.asked == ["plan", "analysis", "review", "analysis", "review", "advice"]
    tools = [item["tool"] for item in analyst.get(f"/runs/{run['id']}/evidence").json()]
    assert tools.count("get_metric_series") == 3
    assert len(tools) <= MAX_CALLS


def test_an_invented_citation_is_sent_back_and_never_believed(
    analyst: Person, database: MigratedDatabase
) -> None:
    def invent(prompt: str) -> AnalysisAnswer:
        answer = analyse(prompt)
        for item in answer.hypotheses[0].claims:
            item.quote = "every request failed"
        return answer

    provider = ScriptedProvider(analysis=invent)
    run, report = investigate(analyst, database, provider)

    assert "The quote is not in that evidence" in provider.seen[3]
    assert (run["diagnosis"], report["confidence"]) == ("inconclusive", "insufficient")
    # The false claims stay visible, with the reason, instead of being quietly removed.
    assert all(claim["problems"] for claim in report["hypotheses"][0]["claims"])


def test_malformed_answers_end_in_a_partial_report(
    analyst: Person, database: MigratedDatabase
) -> None:
    class Nonsense(ScriptedProvider):
        async def ask(self, *arguments: Any) -> g.RawAnswer:
            answer = await super().ask(*arguments)
            if self.asked[-1] != "analysis":
                return answer
            return g.RawAnswer("{", "script-1", g.Usage(7, 7))

    provider = Nonsense()
    run, report = investigate(analyst, database, provider)

    assert (run["status"], run["stop_reason"]) == ("partial", "invalid_output")
    assert provider.asked == ["plan", "analysis", "analysis"]  # one repair, then it gives up
    assert (report["diagnosis"], report["hypotheses"]) == ("inconclusive", [])
    assert report["usage"]["input_tokens"] == 114  # failed attempts are counted too


def test_a_failed_review_keeps_confidence_low(analyst: Person, database: MigratedDatabase) -> None:
    provider = ScriptedProvider(review=g.ModelError(g.FailureCode.REFUSED))
    run, report = investigate(analyst, database, provider)

    assert (run["status"], report["confidence"]) == ("partial", "tentative")
    assert report["usage"]["unknown_calls"] == 1


def test_a_broken_source_does_not_disappear(
    analyst: Person, database: MigratedDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = ToolBroker.call

    async def broken(self: ToolBroker, tool: str, request: e.Request) -> e.ToolResult:
        if tool == "compare_windows":
            return e.failure("timeout")
        if tool == "list_changes":
            raise ValueError("unexpected")
        return await real(self, tool, request)

    monkeypatch.setattr(ToolBroker, "call", broken)

    def logs_only(prompt: str) -> AnalysisAnswer:
        cause = HypothesisAnswer(
            title="Pool", mechanism="m", claims=[claim(prompt, "DB_POOL_TIMEOUT: ")], missing=[]
        )
        return AnalysisAnswer(
            summary="s", impact=[], hypotheses=[cause], conclusion="inconclusive", follow_up=[]
        )

    run, report = investigate(analyst, database, ScriptedProvider(analysis=logs_only))

    assert run["diagnosis"] == "inconclusive"
    assert any("changes part failed" in warning for warning in report["warnings"])
    assert sum("failed" in gap["note"] for gap in report["gaps"]) == 4


def test_a_restart_continues_without_repeating_work(
    analyst: Person, database: MigratedDatabase
) -> None:
    run = start(analyst)
    dying = ScriptedProvider(review=OSError("the worker is gone"))
    with pytest.raises(OSError, match="gone"):
        work(database, dying)
    before = analyst.get(f"/runs/{run}/evidence").json()
    sql(database, "UPDATE opsmind.jobs SET lease_until = now() WHERE status = 'running'")

    second = ScriptedProvider()
    work(database, second)

    assert dying.asked == ["plan", "analysis", "review"]
    assert second.asked == ["review", "advice"]
    # Only the runbook search, which belongs to a later step, was added.
    assert analyst.get(f"/runs/{run}/evidence").json()[:-1] == before
    report = analyst.get(f"/runs/{run}/report").json()["report"]
    assert report["diagnosis"] == "probable_cause"
    # Nobody knows what the lost call cost, so it is reported as unknown and not as zero.
    assert (report["usage"]["calls"], report["usage"]["unknown_calls"]) == (5, 1)
    keys = [item["summary"] for item in events(analyst, run)]
    assert sum("Compared 1 possible causes" in key for key in keys) == 1


@pytest.mark.parametrize("kind", ["investigation", "evidence_collection"])
def test_a_running_job_can_be_cancelled(
    analyst: Person, database: MigratedDatabase, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    run = start(analyst, kind=kind)
    real = ToolBroker.call

    async def cancel_first(self: ToolBroker, tool: str, request: e.Request) -> e.ToolResult:
        if self.calls == 0:
            sql(
                database, "UPDATE opsmind.jobs SET cancel_requested = true WHERE status = 'running'"
            )
        return await real(self, tool, request)

    monkeypatch.setattr(ToolBroker, "call", cancel_first)
    provider = ScriptedProvider()
    work(database, provider)

    assert analyst.get(f"/runs/{run}").json()["status"] == "cancelled"
    assert "analysis" not in provider.asked


def test_the_call_limit_ends_the_run(
    analyst: Person, database: MigratedDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "MAX_MODEL_CALLS", 2)
    provider = ScriptedProvider()
    run, report = investigate(analyst, database, provider)

    assert provider.asked == ["plan", "analysis"]
    assert (run["status"], run["stop_reason"]) == ("partial", "budget_exhausted")
    assert report["confidence"] == "tentative"


def test_without_an_ai_nothing_is_diagnosed(analyst: Person, database: MigratedDatabase) -> None:
    run = start(analyst)
    work(database, None)
    result = analyst.get(f"/runs/{run}").json()

    assert result["status"] == "failed"
    assert result["stop_reason"] == "provider_unavailable:not_configured"
    assert result["diagnosis"] is None
    assert analyst.get(f"/runs/{run}/report").status_code == 404

    analyst.client.app.state.ai = AiStatus()  # type: ignore[attr-defined]
    refused = analyst.post(f"/incidents/{result['incident_id']}/runs", {"kind": "investigation"})
    assert refused.json()["error"]["code"] == "ai_not_configured"


def test_one_ai_call_can_be_compared_with_separate_roles(
    analyst: Person, database: MigratedDatabase
) -> None:
    provider = ScriptedProvider()
    run, report = investigate(analyst, database, provider, "single")

    assert provider.asked == ["single"]
    assert (run["profile"], report["profile"]) == ("single", "single")
    assert report["diagnosis"] == "probable_cause"  # the same rules decided
    assert any("not independent" in warning for warning in report["warnings"])


def test_reports_are_private(
    analyst: Person, new_person: NewPerson, database: MigratedDatabase
) -> None:
    run, _ = investigate(analyst, database, ScriptedProvider())
    assert new_person().get(f"/runs/{run['id']}/report").status_code == 404

    engine = create_engine(database.app_url)
    with engine.connect() as connection, pytest.raises(Exception, match="permission denied"):
        connection.execute(text("SELECT 1 FROM checkpoints.checkpoints"))
    engine.dispose()


def test_a_used_up_daily_limit_is_explained(analyst: Person, database: MigratedDatabase) -> None:
    run = start(analyst)
    limit = g.ModelError(g.FailureCode.RATE_LIMITED, wait=70_053)
    work(database, ScriptedProvider(plan=limit))
    assert "It allows more in about 19 hours." in events(analyst, run)[-1]["summary"]
