"""Versioned runbooks and their search index."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

TENANT = "tenant_id = nullif(current_setting('opsmind.tenant_id', true), '')::uuid"

# The vector extension is installed by deploy/postgres/setup.sql, which runs as the superuser.
TABLES = """
ALTER TABLE opsmind.snapshots ADD COLUMN environment text NOT NULL DEFAULT 'production';

CREATE TABLE opsmind.documents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES opsmind.tenants,
    key text NOT NULL,
    version integer NOT NULL,
    fingerprint text NOT NULL,
    path text NOT NULL,
    title text NOT NULL,
    owner text NOT NULL,
    service text,
    environment text,
    effective_from timestamptz NOT NULL,
    effective_to timestamptz,
    content text NOT NULL,
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, key, version)
);
CREATE TABLE opsmind.library_indexes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES opsmind.tenants,
    fingerprint text NOT NULL,
    chunker_version text NOT NULL,
    embedding_model text NOT NULL,
    published boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, fingerprint)
);
CREATE UNIQUE INDEX one_published_index ON opsmind.library_indexes (tenant_id) WHERE published;
-- The same passage has the same ID in every index.
CREATE TABLE opsmind.passages (
    index_id uuid NOT NULL,
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    document_id uuid NOT NULL,
    heading text NOT NULL,
    start_line integer NOT NULL,
    end_line integer NOT NULL,
    text text NOT NULL,
    tokens integer NOT NULL,
    truncated boolean NOT NULL,
    identifiers text[] NOT NULL,
    words tsvector NOT NULL GENERATED ALWAYS AS (
        setweight(to_tsvector('english', heading), 'A') || to_tsvector('english', text)
    ) STORED,
    embedding extensions.vector(384) NOT NULL,
    PRIMARY KEY (index_id, id),
    FOREIGN KEY (tenant_id, index_id) REFERENCES opsmind.library_indexes (tenant_id, id),
    FOREIGN KEY (tenant_id, document_id) REFERENCES opsmind.documents (tenant_id, id)
);
CREATE INDEX ON opsmind.passages USING gin (words);
CREATE INDEX ON opsmind.passages USING gin (identifiers);

GRANT SELECT ON opsmind.documents, opsmind.library_indexes, opsmind.passages TO opsmind_reader;
GRANT SELECT ON opsmind.documents, opsmind.library_indexes TO opsmind_app, opsmind_worker;
"""


def upgrade() -> None:
    op.execute(TABLES)
    for table in ("documents", "library_indexes", "passages"):
        op.execute(f"ALTER TABLE opsmind.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_only ON opsmind.{table} USING ({TENANT})")


def downgrade() -> None:
    raise NotImplementedError("this would delete the library; restore a backup instead")
