"""Checks whether the database can be used by this version of the application."""

import asyncio
import logging
from collections.abc import Coroutine
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_SECONDS = 2
STATEMENT_TIMEOUT_MS = 2000
CHECK_TIMEOUT_SECONDS = 4


class DatabaseState(StrEnum):
    OK = "ok"
    UNAVAILABLE = "unavailable"


class SchemaState(StrEnum):
    CURRENT = "current"
    NOT_CURRENT = "not_current"  # not migrated, or migrated by a different version
    UNKNOWN = "unknown"  # the database could not be asked


@dataclass(frozen=True)
class Readiness:
    database: DatabaseState
    schema: SchemaState

    @property
    def ready(self) -> bool:
        return self.database is DatabaseState.OK and self.schema is SchemaState.CURRENT


UNAVAILABLE = Readiness(DatabaseState.UNAVAILABLE, SchemaState.UNKNOWN)


def create_runtime_engine(url: str) -> AsyncEngine:
    """Create the engine. It connects on first use, so the API can start while the DB is down."""
    return create_async_engine(
        url,
        pool_size=5,
        max_overflow=0,
        pool_timeout=CONNECT_TIMEOUT_SECONDS,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={
            "connect_timeout": CONNECT_TIMEOUT_SECONDS,
            "options": f"-c statement_timeout={STATEMENT_TIMEOUT_MS}",
        },
    )


async def _query(engine: AsyncEngine, expected_revision: str) -> Readiness:
    try:
        async with engine.connect() as connection:
            try:
                found = await connection.scalar(
                    text("SELECT version_num FROM opsmind.alembic_version")
                )
            except ProgrammingError:
                # Connected, but the table is absent or not yet granted to this role.
                return Readiness(DatabaseState.OK, SchemaState.NOT_CURRENT)
    except (SQLAlchemyError, OSError) as error:
        # Driver messages can contain internal host names, so only the type is logged.
        logger.warning("database readiness check failed: %s", type(error).__name__)
        return UNAVAILABLE
    schema = SchemaState.CURRENT if found == expected_revision else SchemaState.NOT_CURRENT
    return Readiness(DatabaseState.OK, schema)


_abandoned: set[asyncio.Task[Readiness]] = set()  # keeps tasks alive until they clean up


async def within_deadline(check: Coroutine[Any, Any, Readiness], seconds: float) -> Readiness:
    """Return by the deadline even if cleaning up a frozen connection takes longer.

    `asyncio.timeout` is not enough: it waits for the cancelled driver call to finish.
    """
    task = asyncio.create_task(check)
    done, _ = await asyncio.wait({task}, timeout=seconds)
    if done:
        return task.result()
    logger.warning("database readiness check gave no answer within %ss", seconds)
    _abandoned.add(task)
    task.add_done_callback(_abandoned.discard)
    task.cancel()
    return UNAVAILABLE


async def check_readiness(engine: AsyncEngine, expected_revision: str) -> Readiness:
    """Ask the real database. Nothing is cached, so the answer is never stale."""
    return await within_deadline(_query(engine, expected_revision), CHECK_TIMEOUT_SECONDS)
