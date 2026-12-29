"""LangGraph's own tables. They live in the `checkpoints` schema and only the worker uses them."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg import AsyncConnection, Connection
from psycopg.rows import dict_row
from sqlalchemy import URL, make_url

from opsmind.domain.errors import LeaseLostError

SEARCH_PATH = "-c search_path=checkpoints"


def _conninfo(url: str | URL) -> str:
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


def prepare(url: str, lock: int) -> None:
    """LangGraph creates and upgrades its tables itself, partly outside a transaction."""
    with Connection.connect(
        _conninfo(url),
        options=SEARCH_PATH,
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
    ) as connection:
        connection.execute("SELECT pg_advisory_lock(%s)", (lock,))
        PostgresSaver(connection).setup()
        connection.execute("GRANT USAGE ON SCHEMA checkpoints TO opsmind_worker")
        connection.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON checkpoints, checkpoint_blobs, "
            "checkpoint_writes TO opsmind_worker"
        )


@asynccontextmanager
async def open_checkpoints(url: str | URL, run_id: UUID) -> AsyncIterator[AsyncPostgresSaver]:
    """Checkpoint storage that only one worker at a time can use for this run.

    The lock belongs to the same connection that writes the checkpoints. If the connection is lost
    the lock goes with it, and so does the ability to write.
    """
    async with await AsyncConnection.connect(
        _conninfo(url),
        options=SEARCH_PATH,
        connect_timeout=5,
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
    ) as connection:
        found = await connection.execute(
            "SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS locked", (str(run_id),)
        )
        row = await found.fetchone()
        if row is None or not row["locked"]:
            raise LeaseLostError  # the earlier worker is still alive; try again later
        yield AsyncPostgresSaver(connection, serde=JsonPlusSerializer(allowed_msgpack_modules=None))
