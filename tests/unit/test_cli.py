from pathlib import Path

import pytest

from opsmind import cli
from opsmind.env_file import PASSWORD_NAMES
from opsmind.persistence.migrations import MigrationsNotFoundError, head_revision


@pytest.fixture(autouse=True)
def _empty_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for name in (
        "OPSMIND_DATABASE_URL",
        "OPSMIND_MIGRATION_DATABASE_URL",
        "OPSMIND_WORKER_DATABASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)


def test_init_env_creates_distinct_passwords_without_printing_them(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["init-env"]) == 0

    lines = Path(".env").read_text(encoding="utf-8").splitlines()
    values = dict(line.split("=", 1) for line in lines if not line.startswith("#"))
    passwords = {values[name] for name in PASSWORD_NAMES}
    output = capsys.readouterr()
    assert len(passwords) == len(PASSWORD_NAMES)
    assert all(len(password) == 48 for password in passwords)
    assert not any(password in output.out + output.err for password in passwords)


def test_init_env_adds_only_what_is_missing() -> None:
    before = "KEEP=me\nOPSMIND_DB_APP_PASSWORD=mine"
    Path(".env").write_text(before, encoding="utf-8")

    assert cli.main(["init-env"]) == 0
    after = Path(".env").read_text(encoding="utf-8")
    assert after.startswith(before + "\n")
    assert after.count("OPSMIND_DB_APP_PASSWORD") == 1
    assert "OPSMIND_DB_WORKER_PASSWORD=" in after

    assert cli.main(["init-env"]) == 0
    assert Path(".env").read_text(encoding="utf-8") == after


@pytest.mark.parametrize(
    ("command", "variable"),
    [
        ("serve", "OPSMIND_DATABASE_URL"),
        ("migrate", "OPSMIND_MIGRATION_DATABASE_URL"),
        ("worker", "OPSMIND_WORKER_DATABASE_URL"),
    ],
)
def test_commands_refuse_to_start_without_their_database_url(
    command: str, variable: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main([command]) == 2
    assert variable in capsys.readouterr().err


def test_head_revision_needs_the_migrations_folder() -> None:
    with pytest.raises(MigrationsNotFoundError):
        head_revision()
