"""Alembic environment. `opsmind.persistence.migrations` supplies the connection."""

from alembic import context

connection = context.config.attributes.get("connection")
if connection is None:
    raise RuntimeError("run migrations with `python -m opsmind migrate`")

context.configure(connection=connection, target_metadata=None, version_table_schema="opsmind")
with context.begin_transaction():
    context.run_migrations()
