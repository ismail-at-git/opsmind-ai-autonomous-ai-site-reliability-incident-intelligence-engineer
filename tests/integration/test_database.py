import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ProgrammingError

from conftest import MigratedDatabase, get_ready
from opsmind.persistence.migrations import head_revision, upgrade

READY = {"status": "ready", "database": "ok", "database_schema": "current"}
NOT_MIGRATED = {"status": "not_ready", "database": "ok", "database_schema": "not_current"}
UNAVAILABLE = {"status": "not_ready", "database": "unavailable", "database_schema": "unknown"}


def test_empty_database_is_not_ready_until_it_is_migrated(database: MigratedDatabase) -> None:
    assert database.ready_before_migration == (503, NOT_MIGRATED)
    assert get_ready(database.app_url, head_revision()) == (200, READY)


def test_migrating_twice_changes_nothing(database: MigratedDatabase) -> None:
    assert upgrade(database.owner_url) == head_revision()
    assert get_ready(database.app_url, head_revision()) == (200, READY)


def test_schema_from_another_version_is_not_ready(database: MigratedDatabase) -> None:
    assert get_ready(database.app_url, "9999") == (503, NOT_MIGRATED)


def test_unreachable_database_is_reported(database: MigratedDatabase) -> None:
    closed_port = make_url(database.app_url).set(port=1)
    url = closed_port.render_as_string(hide_password=False)

    assert get_ready(url, head_revision()) == (503, UNAVAILABLE)


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE opsmind.intruder (id int)",
        "CREATE TABLE public.intruder (id int)",
        "CREATE SCHEMA intruder",
        "CREATE TEMP TABLE intruder (id int)",
        "ALTER TABLE opsmind.alembic_version ADD COLUMN intruder int",
        "DROP TABLE opsmind.alembic_version",
        "UPDATE opsmind.alembic_version SET version_num = 'intruder'",
        "DELETE FROM opsmind.alembic_version",
        "CREATE ROLE intruder",
        "SET ROLE opsmind_owner",
    ],
)
def test_runtime_role_cannot_change_the_schema(app_engine: Engine, statement: str) -> None:
    with app_engine.connect() as connection, pytest.raises(ProgrammingError) as caught:
        connection.execute(text(statement))

    # 42501 is insufficient_privilege, so a typing mistake cannot pass this test.
    assert getattr(caught.value.orig, "sqlstate", None) == "42501"


def test_neither_application_role_is_privileged(database: MigratedDatabase) -> None:
    engine = create_engine(database.owner_url)
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT rolname, rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls "
                "FROM pg_roles WHERE rolname LIKE 'opsmind%' ORDER BY rolname"
            )
        ).all()
    engine.dispose()

    assert [tuple(row) for row in rows] == [
        ("opsmind_app", False),
        ("opsmind_owner", False),
        ("opsmind_reader", False),
        ("opsmind_worker", False),
    ]
