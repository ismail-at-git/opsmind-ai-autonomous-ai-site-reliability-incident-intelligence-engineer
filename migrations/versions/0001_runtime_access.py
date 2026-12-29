"""Let the runtime role read the schema revision, and nothing else.

Later migrations grant access table by table. There are no default privileges, so a new table
is closed to the API until its migration opens it.
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT USAGE ON SCHEMA opsmind TO opsmind_app")
    op.execute("GRANT SELECT ON opsmind.alembic_version TO opsmind_app")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON opsmind.alembic_version FROM opsmind_app")
    op.execute("REVOKE USAGE ON SCHEMA opsmind FROM opsmind_app")
