"""Settings that are compared in experiments, and the exported record of a run."""

import json

import pytest

from conftest import MigratedDatabase, NewPerson, Person
from opsmind.cli import main
from opsmind.domain.export import RunExport
from scripted import ScriptedProvider
from test_investigation import start, work
from test_runs import events


def investigate(person: Person, database: MigratedDatabase, **settings: object) -> str:
    """The same incident with the given settings."""
    run = start(person, settings=settings)
    work(database, ScriptedProvider())
    return run


@pytest.mark.parametrize(
    ("settings", "gone"),
    [
        ({"memory": False}, "No similar incident has been reviewed."),
        ({"profile": "single"}, "Compared 1 possible causes. Too few connections."),
    ],
)
def test_a_setting_changes_what_really_runs(
    analyst: Person, database: MigratedDatabase, settings: dict[str, object], gone: str
) -> None:
    usual = [event["summary"] for event in events(analyst, investigate(analyst, database))]
    other = investigate(analyst, database, **settings)
    changed = [event["summary"] for event in events(analyst, other)]
    assert gone in usual
    assert gone not in changed
    run = analyst.get(f"/runs/{other}").json()
    assert {name: run[name] for name in settings} == settings


def test_search_settings_reach_the_search(analyst: Person, database: MigratedDatabase) -> None:
    run = investigate(analyst, database, search_mode="dense", rerank=False)
    items = analyst.get(f"/runs/{run}/evidence").json()
    request = next(item for item in items if item["tool"] == "search_docs")["request"]
    assert (request["mode"], request["rerank"]) == ("dense", False)


def test_the_export_is_complete_valid_and_private(
    analyst: Person,
    new_person: NewPerson,
    database: MigratedDatabase,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run = investigate(analyst, database)
    response = analyst.get(f"/runs/{run}/export")
    export = RunExport.model_validate_json(response.text)

    assert [call.purpose for call in export.model_calls] == ["plan", "analyse", "review", "advise"]
    assert len(export.evidence) == len(analyst.get(f"/runs/{run}/evidence").json())
    assert (len(export.reports), export.proposal is not None) == (1, True)
    assert export.run.request_id
    assert export.cost_usd is None  # no price was configured, so it is unknown and not zero
    assert new_person().get(f"/runs/{run}/export").status_code == 404

    # The command prints the same record.
    monkeypatch.setenv("OPSMIND_DATABASE_URL", database.app_url)
    assert main(["export", "--tenant", analyst.tenant, "--run", run]) == 0
    assert json.loads(capsys.readouterr().out)["evidence"] == response.json()["evidence"]
    assert main(["export", "--tenant", "nobody", "--run", run]) == 1


def test_incidents_can_be_filtered(analyst: Person, new_person: NewPerson) -> None:
    analyst.post("/incidents", analyst.incident(reported_severity="sev1", title="Critical"))
    analyst.post("/incidents", analyst.incident(reported_severity="sev4", title="Minor"))
    found = analyst.get("/incidents?severity=sev1").json()["items"]
    assert [item["title"] for item in found] == ["Critical"]
    service = analyst.services[0]["id"]
    assert len(analyst.get(f"/incidents?service_id={service}").json()["items"]) == 2
    assert new_person().get(f"/incidents?service_id={service}").json()["items"] == []
