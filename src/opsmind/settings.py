"""Typed configuration loaded from OPSMIND_* environment variables or a local .env file."""

from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, ValidationError, field_validator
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
        env_ignore_empty=True,
    )

    env: Environment = Environment.LOCAL
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # Restricted role used by the API.
    database_url: SecretStr | None = None
    # Schema owner, given only to the migration command.
    migration_database_url: SecretStr | None = None
    # Role used by the background worker.
    worker_database_url: SecretStr | None = None
    # Read-only role of the evidence server that the worker starts.
    reader_database_url: SecretStr | None = None
    # The AI model. Without a provider and its key, AI features report "not configured".
    ai_provider: Literal["gemini", "claude"] | None = None
    ai_model: str | None = Field(default=None, pattern=r"^[\w.:-]{1,80}$")
    gemini_api_key: SecretStr | None = None
    claude_api_key: SecretStr | None = None
    # Prices for one million tokens in US dollars. Without them, a cost is shown as unknown.
    ai_input_price: Decimal | None = Field(default=None, ge=0)
    ai_output_price: Decimal | None = Field(default=None, ge=0)
    # Where and when the prices were read, for example gemini-2026-12.
    ai_price_version: str = Field(default="unnamed", max_length=60)
    # Whether the worker has a key. The API reports this and never sees the key itself.
    gemini_key_present: bool = False
    claude_key_present: bool = False
    # Folder with the downloaded document search models.
    models_directory: Path | None = None
    # How long a silent worker keeps its job before another one takes over.
    worker_lease_seconds: int = Field(default=30, ge=6, le=600)
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    # Folder with the built web interface. Unset means API only.
    web_directory: Path | None = None

    @field_validator(
        "database_url", "migration_database_url", "worker_database_url", "reader_database_url"
    )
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
