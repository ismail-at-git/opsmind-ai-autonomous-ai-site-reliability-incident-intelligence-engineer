"""Typed configuration loaded from OPSMIND_* environment variables or a local .env file."""

from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DATABASE_URL_PREFIX = "postgresql+psycopg://"


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    SHARED = "shared"


class SettingsError(Exception):
    """Invalid configuration. The message names fields but never includes their values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OPSMIND_",
        extra="ignore",
        frozen=True,
        hide_input_in_errors=True,
    )

    env: Environment = Environment.LOCAL
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    database_url: SecretStr | None = None

    @field_validator("database_url")
    @classmethod
    def _require_psycopg(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith(DATABASE_URL_PREFIX):
            raise ValueError(f"must start with {DATABASE_URL_PREFIX}")
        return value


def load_settings(env_file: Path | None = Path(".env")) -> Settings:
    """Load settings, turning validation failures into an error that is safe to print."""
    try:
        return Settings(_env_file=env_file)
    except ValidationError as error:
        problems = "; ".join(
            f"OPSMIND_{'.'.join(str(part) for part in item['loc']).upper()}: {item['msg']}"
            for item in error.errors(include_input=False, include_context=False, include_url=False)
        )
    # Raised outside the except block so the original error is not attached to it.
    raise SettingsError(problems)
