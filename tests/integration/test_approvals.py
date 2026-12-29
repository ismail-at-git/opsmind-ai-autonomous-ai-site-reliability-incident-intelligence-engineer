"""Approval, the simulated change, final reports and reviewed incidents, with a scripted AI."""

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from sqlalchemy import create_engine, text

from conftest import MigratedDatabase, NewPerson, Person, sql
from opsmind.domain.access import Role
from opsmind.persistence import actions
from opsmind.workflows.graph import Investigation
from scripted import ScriptedProvider
from test_investigation import start, work
from test_runs import events

CHANGE = ("db.pool.max_connections", "10", "50")


@pytest.fixture
def approver(analyst: Person, new_person: NewPerson) -> Person:
    return new_person(Role.APPROVER, tenant=analyst.tenant)


def value(database: MigratedDatabase, question: str, **values: object) -> Any:
    engine = create_engine(database.owner_url)
    with engine.connect() as connection:
        found = connection.scalar(text(question), values)
    engine.dispose()
    return found


def overlays(database: MigratedDatabase, run: str) -> int:
    question = (
        "SELECT count(*) FROM opsmind.overlays o JOIN opsmind.proposals p ON p.id = o.proposal_id "
        "WHERE p.run_id = :run"
    )
    return int(value(database, question, run=run))


def waiting(person: Person, database: MigratedDatabase) -> tuple[str, dict[str, Any]]:
    """A run that has found the cause and now waits for a person."""
    run = start(person)
    provider = ScriptedProvider()
    work(database, provider)
    assert person.get(f"/runs/{run}").json()["status"] == "waiting_approval", events(person, run)
    return run, person.get(f"/runs/{run}/proposal").json()


def answer(
    proposal: dict[str, Any], decision: str = "approved", **changes: object
) -> dict[str, Any]:
    return {
        "decision": decision, "version": proposal["version"], "digest": proposal["digest"],
        "comment": "Read it.", **changes,
    }  # fmt: skip


def decide(person: Person, proposal: dict[str, Any], decision: str = "approved") -> None:
    response = person.post(f"/proposals/{proposal['id']}/decision", answer(proposal, decision))
    assert response.status_code == 200, response.text


def code(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def test_an_approved_change_is_applied_and_then_measured(
    analyst: Person,
    approver: Person,
    database: MigratedDatabase,
) -> None:
    before = value(database, "SELECT md5(string_agg(m::text, '' ORDER BY m::text)) "
                             "FROM opsmind.snapshot_metrics m")  # fmt: skip
    run, proposal = waiting(analyst, database)
    body = proposal["proposal"]
    assert (body["setting"], body["current_value"], body["new_value"]) == CHANGE
    assert (proposal["requested_by"], proposal["waiting"]) == (analyst.email, True)
    first = analyst.get(f"/runs/{run}/report").json()
    assert (first["version"], first["report"]["stage"]) == (1, "preliminary")
    assert overlays(database, run) == 0

    decide(approver, proposal)
    assert overlays(database, run) == 0  # a decision alone changes nothing
    provider = ScriptedProvider()
    work(database, provider)

    assert provider.asked == []  # no AI takes part after the decision
    result = analyst.get(f"/runs/{run}").json()
    assert (result["status"], result["recovery"]) == ("completed", "observed_improvement")
    assert overlays(database, run) == 1
    final = analyst.get(f"/runs/{run}/report").json()
    assert (final["version"], final["report"]["stage"]) == (2, "final")
    action = final["report"]["action"]
    assert (action["decision"], action["outcome"]) == ("approved", "applied")
    assert all(m["after"] < m["during"] / 2 for m in action["measured"])
    # The earlier version stays readable, and the recorded data is untouched.
    assert analyst.get(f"/runs/{run}/report?version=1").json()["report"] == first["report"]
    assert before == value(database, "SELECT md5(string_agg(m::text, '' ORDER BY m::text)) "
                                     "FROM opsmind.snapshot_metrics m")  # fmt: skip


def test_who_may_not_decide(
    analyst: Person,
    approver: Person,
    new_person: NewPerson,
    database: MigratedDatabase,
) -> None:
    run, proposal = waiting(analyst, database)
    path = f"/proposals/{proposal['id']}/decision"

    assert code(analyst.post(path, answer(proposal))) == (403, "forbidden")
    admin = new_person(Role.ADMIN, tenant=analyst.tenant)
    assert code(admin.post(path, answer(proposal))) == (403, "forbidden")
    assert code(new_person(Role.APPROVER).post(path, answer(proposal))) == (404, "not_found")

    # Even with the approver role, nobody approves what they asked for.
    sql(
        database,
        "INSERT INTO opsmind.memberships (tenant_id, user_id, role) SELECT m.tenant_id, m.user_id, "
        "'approver' FROM opsmind.memberships m JOIN opsmind.users u ON u.id = m.user_id "
        f"WHERE u.email = '{analyst.email}'",
    )
    assert code(analyst.post(path, answer(proposal))) == (409, "self_approval")
    denied = "SELECT count(*) FROM opsmind.audit_events WHERE action = 'proposal.decide' " \
             "AND outcome = 'denied' AND resource_id = :id"  # fmt: skip
    assert value(database, denied, id=proposal["id"]) == 1
    assert analyst.get(f"/runs/{run}/proposal").json()["decision"] is None


def test_only_the_proposal_that_was_read_can_be_approved(
    analyst: Person,
    approver: Person,
    database: MigratedDatabase,
) -> None:
    run, proposal = waiting(analyst, database)
    path = f"/proposals/{proposal['id']}/decision"
    assert code(approver.post(path, answer(proposal, digest="0" * 64))) == (409, "stale_proposal")
    assert code(approver.post(path, answer(proposal, version=2))) == (409, "stale_proposal")

    # Changed in the database after it was approved: the digest no longer fits.
    decide(approver, proposal)
    sql(database, "UPDATE opsmind.proposals SET body = jsonb_set(body, '{new_value}', '\"60\"') "
                  f"WHERE id = '{proposal['id']}'")  # fmt: skip
    work(database, ScriptedProvider())
    after = analyst.get(f"/runs/{run}/proposal").json()
    assert (after["outcome"], overlays(database, run)) == ("not_applied", 0)
    assert "does not match" in after["reason"]


def test_deciding_twice(
    analyst: Person,
    approver: Person,
    new_person: NewPerson,
    database: MigratedDatabase,
) -> None:
    run, proposal = waiting(analyst, database)
    path = f"/proposals/{proposal['id']}/decision"
    with ThreadPoolExecutor(4) as pool:
        same = list(pool.map(lambda _: approver.post(path, answer(proposal), "k" * 9), range(4)))
    assert {response.status_code for response in same} == {200}
    other = new_person(Role.APPROVER, tenant=analyst.tenant)
    late = other.post(path, answer(proposal, "rejected"))
    assert code(late) == (409, "already_decided")

    work(database, ScriptedProvider())
    assert overlays(database, run) == 1
    count = "SELECT count(*) FROM opsmind.decisions WHERE proposal_id = :id"
    assert value(database, count, id=proposal["id"]) == 1


@pytest.mark.parametrize("how", ["rejected", "expired", "expired_after_approval", "revoked"])
def test_nothing_changes_without_a_valid_approval(
    analyst: Person,
    approver: Person,
    database: MigratedDatabase,
    how: str,
) -> None:
    run, proposal = waiting(analyst, database)
    if how != "expired":
        decide(approver, proposal, "rejected" if how == "rejected" else "approved")
    if how.startswith("expired"):
        sql(database, "UPDATE opsmind.proposals SET expires_at = now() - interval '1 second' "
                      f"WHERE id = '{proposal['id']}'")  # fmt: skip
        sql(database, "UPDATE opsmind.jobs SET wake_at = now() WHERE status = 'waiting'")
        late = approver.post(f"/proposals/{proposal['id']}/decision", answer(proposal))
        assert late.status_code == 409
    if how == "revoked":
        sql(database, "DELETE FROM opsmind.memberships m USING opsmind.users u "
                      f"WHERE u.id = m.user_id AND u.email = '{approver.email}'")  # fmt: skip
    work(database, ScriptedProvider())

    result = analyst.get(f"/runs/{run}").json()
    assert (result["status"], result["recovery"]) == ("completed", "not_attempted")
    assert overlays(database, run) == 0
    report = analyst.get(f"/runs/{run}/report").json()["report"]
    reasons = {
        "rejected": "It was rejected.",
        "expired": "Nobody decided before it expired.",
        "expired_after_approval": "It expired before it could be applied.",
        "revoked": "The person who approved it no longer may.",
    }
    assert (report["action"]["outcome"], report["action"]["reason"]) == (
        "not_applied",
        reasons[how],
    )


def test_a_waiting_run_can_be_cancelled(
    analyst: Person,
    approver: Person,
    database: MigratedDatabase,
) -> None:
    run, proposal = waiting(analyst, database)
    assert analyst.post(f"/runs/{run}/cancel").json()["status"] == "cancelled"
    late = approver.post(f"/proposals/{proposal['id']}/decision", answer(proposal))
    assert code(late) == (409, "not_waiting")
    assert overlays(database, run) == 0


@pytest.mark.parametrize("moment", ["before", "after", "measured"])
def test_a_crash_around_the_change_applies_it_once(
    analyst: Person, approver: Person, database: MigratedDatabase,
    monkeypatch: pytest.MonkeyPatch, moment: str,
) -> None:  # fmt: skip
    run, proposal = waiting(analyst, database)
    decide(approver, proposal)
    target = actions.measure if moment == "measured" else actions.carry_out

    async def crash(connection: Any, *arguments: Any) -> None:
        if moment == "measured":
            await target(connection, *arguments)
        raise OSError("the worker is gone")

    if moment == "after":  # the change was committed, but the step was not

        async def no_note(self: Investigation, *arguments: Any) -> None:
            raise OSError("the worker is gone")

        monkeypatch.setattr(Investigation, "note", no_note)
    else:
        monkeypatch.setattr(actions, "measure" if moment == "measured" else "carry_out", crash)
    with pytest.raises(OSError, match="gone"):
        work(database, ScriptedProvider())
    assert overlays(database, run) == (0 if moment == "before" else 1)

    monkeypatch.undo()
    sql(database, "UPDATE opsmind.jobs SET lease_until = now() WHERE status = 'running'")
    work(database, ScriptedProvider())
    assert overlays(database, run) == 1
    result = analyst.get(f"/runs/{run}").json()
    assert (result["status"], result["recovery"]) == ("completed", "observed_improvement")
    shown = [event["summary"] for event in events(analyst, run)]
    assert sum("Changed the simulation" in summary for summary in shown) == 1


def test_a_crash_before_the_wait_was_saved_does_not_skip_the_approval(
    analyst: Person,
    database: MigratedDatabase,
) -> None:
    run, _ = waiting(analyst, database)
    sql(database, "UPDATE opsmind.runs SET status = 'running' WHERE status = 'waiting_approval'")
    sql(database, "UPDATE opsmind.jobs SET status = 'running', lease_until = now() "
                  "WHERE status = 'waiting'")  # fmt: skip
    work(database, ScriptedProvider())
    assert analyst.get(f"/runs/{run}").json()["status"] == "waiting_approval"
    assert overlays(database, run) == 0


def test_no_worker_takes_a_waiting_run(analyst: Person, database: MigratedDatabase) -> None:
    waiting(analyst, database)
    with pytest.raises(AssertionError):  # nothing to claim
        work(database, ScriptedProvider())


LESSON = {
    "title": "Pool limit cut by a configuration change",
    "symptoms": "Requests timed out while waiting for a database connection.",
    "cause": "The limit was 10 instead of 50.",
    "outcome": "Restoring it helped in the simulation.",
}


def seen(person: Person, run: str) -> list[dict[str, Any]]:
    items = person.get(f"/runs/{run}/evidence").json()
    return [item for item in items if item["evidence_class"] == "historical"]


def test_a_reviewed_incident_helps_later_ones_only(
    analyst: Person,
    approver: Person,
    new_person: NewPerson,
    database: MigratedDatabase,
) -> None:
    source, proposal = waiting(analyst, database)
    assert code(approver.post(f"/runs/{source}/episode", LESSON)) == (409, "run_active")
    decide(approver, proposal, "rejected")
    work(database, ScriptedProvider())
    assert code(analyst.post(f"/runs/{source}/episode", LESSON)) == (403, "forbidden")
    saved = approver.post(f"/runs/{source}/episode", LESSON)
    assert (saved.status_code, saved.json()["report_version"]) == (201, 2)
    assert code(approver.post(f"/runs/{source}/episode", LESSON)) == (409, "cannot_review")

    def later(dataset: str, person: Person = analyst) -> list[dict[str, Any]]:
        run = start(person, code=dataset)
        work(database, ScriptedProvider(analysis=RuntimeError("only the evidence matters here")))
        return seen(person, run)

    found = later("SIM-E62D")  # two months later, and it also says "times out"
    assert found[0]["result"]["data"]["episodes"][0]["title"] == LESSON["title"]
    assert later("SIM-7F3A")[0]["result"]["status"] == "empty"  # its own dataset

    # Switched off, it is not even asked.
    data = next(d for d in analyst.get("/datasets").json() if d["code"] == "SIM-E62D")
    incident = analyst.post("/incidents", analyst.incident(
        service_id=data["service_id"], snapshot_id=data["id"],
        window_start=data["window_start"], window_end=data["window_end"],
    )).json()["id"]  # fmt: skip
    run = analyst.post(f"/incidents/{incident}/runs", {"kind": "investigation", "memory": False})
    work(database, ScriptedProvider(analysis=RuntimeError("stop")))
    assert seen(analyst, run.json()["id"]) == []

    revoked = approver.post(f"/episodes/{saved.json()['id']}/revoke")
    assert revoked.json()["revoked_at"] is not None
    assert later("SIM-E62D")[0]["result"]["status"] == "empty"
    assert new_person(Role.APPROVER).get("/episodes").json() == []


def test_a_report_can_be_downloaded_without_active_content(
    analyst: Person,
    new_person: NewPerson,
    database: MigratedDatabase,
) -> None:
    run, _ = waiting(analyst, database)
    sql(database, "UPDATE opsmind.reports SET body = jsonb_set(body, '{summary}', "
                  "'\"<script>x</script> ![a](http://evil.test)\\n# Fake\"') "
                  f"WHERE run_id = '{run}'")  # fmt: skip
    response = analyst.get(f"/runs/{run}/report.md")
    assert response.headers["content-type"].startswith("text/markdown")
    assert "attachment" in response.headers["content-disposition"]
    assert "&lt;script&gt;" in response.text
    for unsafe in ("<script", "![a]", "http://", "\n# Fake"):
        assert unsafe not in response.text
    assert "First DB\\_POOL\\_TIMEOUT in the logs" in response.text
    assert new_person().get(f"/runs/{run}/report.md").status_code == 404
