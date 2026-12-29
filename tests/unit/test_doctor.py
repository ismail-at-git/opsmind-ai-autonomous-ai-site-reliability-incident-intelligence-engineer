import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from opsmind import cli, doctor
from opsmind.doctor import Check, CommandResult, Status, check_command, check_disk, check_python


def test_missing_and_unavailable_are_different_states() -> None:
    def not_installed(_: Sequence[str]) -> CommandResult | None:
        return None

    def not_running(_: Sequence[str]) -> CommandResult | None:
        return CommandResult(succeeded=False, output="")

    missing = check_command("Docker", ["docker"], "install it", not_installed)
    unavailable = check_command("Docker", ["docker"], "start it", not_running)

    assert missing == Check("Docker", Status.MISSING, "install it")
    assert unavailable == Check("Docker", Status.UNAVAILABLE, "start it")


def test_python_and_disk_limits() -> None:
    assert check_python((3, 12)).status is Status.OK
    assert check_python((3, 14)).status is Status.INVALID
    assert check_disk(20 * 1024**3).status is Status.OK
    assert check_disk(20 * 1024**3 - 1).status is Status.INVALID


def test_run_command_reports_real_outcomes() -> None:
    assert doctor.run_command(["opsmind-no-such-program"]) is None
    assert doctor.run_command([sys.executable, "-c", "print('hi')"]) == CommandResult(True, "hi")
    assert doctor.run_command([sys.executable, "-c", "raise SystemExit(3)"]) == CommandResult(
        False, ""
    )


def test_run_command_survives_a_hung_program(monkeypatch: pytest.MonkeyPatch) -> None:
    def hang(*_: object, **__: object) -> None:
        raise subprocess.TimeoutExpired("docker", doctor.COMMAND_TIMEOUT_SECONDS)

    monkeypatch.setattr(subprocess, "run", hang)

    result = doctor.run_command([sys.executable])

    assert result is not None
    assert not result.succeeded
    assert "no response" in result.output


def test_invalid_settings_are_reported_without_the_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPSMIND_DATABASE_URL", "mysql://app:hunter2@localhost/opsmind")

    check = doctor.check_settings(tmp_path / "absent.env")

    assert check.status is Status.INVALID
    assert "hunter2" not in check.detail


@pytest.mark.parametrize(("status", "exit_code"), [(Status.OK, 0), (Status.MISSING, 1)])
def test_doctor_exit_code_matches_the_result(
    status: Status,
    exit_code: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "run_checks", lambda: [Check("Docker engine", status, "detail")])

    assert cli.main(["doctor"]) == exit_code
    assert "Docker engine" in capsys.readouterr().out
