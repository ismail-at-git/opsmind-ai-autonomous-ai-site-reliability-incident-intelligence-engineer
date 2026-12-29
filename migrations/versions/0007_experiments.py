"""Search settings per run, for comparisons, and the request that started it."""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE opsmind.runs
            ADD COLUMN search_mode text NOT NULL DEFAULT 'hybrid'
                CHECK (search_mode IN ('hybrid', 'dense')),
            ADD COLUMN rerank boolean NOT NULL DEFAULT true,
            ADD COLUMN request_id text;
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE opsmind.runs DROP COLUMN search_mode, DROP COLUMN rerank, "
        "DROP COLUMN request_id"
    )
