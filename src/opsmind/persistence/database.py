"""Transactions, with or without a tenant."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine


class Database:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    @asynccontextmanager
    async def identity(self) -> AsyncIterator[AsyncConnection]:
        """For accounts and sessions. Row-level security hides all tenant data here."""
        async with self.engine.begin() as connection:
            yield connection

    @asynccontextmanager
    async def tenant(self, tenant_id: UUID) -> AsyncIterator[AsyncConnection]:
        """One transaction limited to one tenant. The limit ends with the transaction, so a
        pooled connection cannot carry it into the next request."""
        async with self.engine.begin() as connection:
            await connection.execute(
                text("SELECT set_config('opsmind.tenant_id', :tenant, true)"),
                {"tenant": str(tenant_id)},
            )
            yield connection
