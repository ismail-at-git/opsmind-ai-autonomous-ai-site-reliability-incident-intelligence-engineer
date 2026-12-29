"""Runs Alembic migrations. Only the migration role uses `upgrade`; the API only reads the head."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text

MIGRATIONS_DIRECTORY = Path("migrations")  # relative to the project root, or /app in the image
MIGRATION_LOCK_ID = 7_310_001


class MigrationsNotFoundError(Exception):
    """The command was started outside the project root."""


def _config(directory: Path) -> Config:
    if not (directory / "env.py").is_file():
        raise MigrationsNotFoundError(f"no migrations in {directory.resolve()}")
    config = Config()
    config.set_main_option("script_location", str(directory).replace("%", "%%"))
    return config


def head_revision(directory: Path = MIGRATIONS_DIRECTORY) -> str:
    """The schema revision this version of the code expects."""
    head = ScriptDirectory.from_config(_config(directory)).get_current_head()
    if head is None:
        raise MigrationsNotFoundError(f"no revisions in {directory.resolve()}")
    return head


def upgrade(url: str, directory: Path = MIGRATIONS_DIRECTORY) -> str:
    """Upgrade to the newest revision in one transaction and return that revision."""
    config = _config(directory)
    engine = create_engine(url, hide_parameters=True, connect_args={"connect_timeout": 10})
    try:
        with engine.begin() as connection:
            # A second migration started by mistake waits here instead of racing.
            connection.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": MIGRATION_LOCK_ID})
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
    finally:
        engine.dispose()
    # Imported here because the API uses this module too, and does not need LangGraph.
    from opsmind.persistence.checkpoints import prepare

    prepare(url, MIGRATION_LOCK_ID)
    return head_revision(directory)
