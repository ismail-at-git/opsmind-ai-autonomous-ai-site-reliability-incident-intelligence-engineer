import traceback
from pathlib import Path

import pytest
from pydantic import ValidationError

from opsmind.settings import Environment, SettingsError, load_settings

SECRET = "hunter2-do-not-print"  # noqa: S105 - fake value used to detect leaks


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPSMIND_ENV", "OPSMIND_LOG_LEVEL", "OPSMIND_DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)


def test_defaults_do_not_invent_a_database() -> None:
    settings = load_settings(env_file=None)

    assert settings.env is Environment.LOCAL
    assert settings.database_url is None


def test_environment_variable_overrides_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("OPSMIND_ENV=test\nOPSMIND_LOG_LEVEL=ERROR\n", encoding="utf-8")
    monkeypatch.setenv("OPSMIND_LOG_LEVEL", "DEBUG")

    settings = load_settings(env_file)

    assert settings.env is Environment.TEST
    assert settings.log_level == "DEBUG"


def test_valid_database_url_is_masked_when_printed(monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"postgresql+psycopg://app:{SECRET}@localhost/opsmind"
    monkeypatch.setenv("OPSMIND_DATABASE_URL", url)

    settings = load_settings(env_file=None)

    assert settings.database_url is not None
    assert settings.database_url.get_secret_value() == url
    assert SECRET not in repr(settings)
    assert SECRET not in settings.model_dump_json()


def test_invalid_settings_name_the_field_but_never_the_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPSMIND_DATABASE_URL", f"mysql://app:{SECRET}@localhost/opsmind")
    monkeypatch.setenv("OPSMIND_ENV", SECRET)

    with pytest.raises(SettingsError) as caught:
        load_settings(env_file=None)

    printed = "".join(traceback.format_exception(caught.value))
    assert "OPSMIND_DATABASE_URL" in printed
    assert "OPSMIND_ENV" in printed
    assert SECRET not in printed


def test_settings_cannot_be_changed_after_loading() -> None:
    settings = load_settings(env_file=None)

    with pytest.raises(ValidationError):
        settings.env = Environment.SHARED  # type: ignore[misc]


def test_ai_status_never_contains_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from opsmind.api.capabilities import ai_status

    monkeypatch.setenv("OPSMIND_AI_PROVIDER", "gemini")
    monkeypatch.setenv("OPSMIND_AI_MODEL", "")
    monkeypatch.setenv("OPSMIND_GEMINI_API_KEY", "very-secret")
    monkeypatch.setenv("OPSMIND_GEMINI_KEY_PRESENT", "true")
    status = ai_status(load_settings(None))

    assert (status.provider, status.model) == ("gemini", "gemini-3.5-flash-lite")
    assert status.key_present
    assert "very-secret" not in status.model_dump_json()

    monkeypatch.setenv("OPSMIND_AI_PROVIDER", "claude")
    assert not ai_status(load_settings(None)).key_present
