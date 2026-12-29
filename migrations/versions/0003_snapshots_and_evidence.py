"""Synthetic snapshots, tool capabilities and the evidence ledger."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

TENANT = "tenant_id = nullif(current_setting('opsmind.tenant_id', true), '')::uuid"
SNAPSHOT = "nullif(current_setting('opsmind.snapshot_id', true), '')::uuid"

TABLES = """
CREATE TABLE opsmind.snapshots (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES opsmind.tenants,
    code text NOT NULL,
    version integer NOT NULL,
    fingerprint text NOT NULL,
    seed integer NOT NULL,
    clock timestamptz NOT NULL,
    service text NOT NULL,
    reported_symptoms text NOT NULL,
    window_start timestamptz NOT NULL,
    window_end timestamptz NOT NULL,
    topology jsonb NOT NULL,
    units jsonb NOT NULL,
    gaps jsonb NOT NULL,
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, code, version)
);
CREATE TABLE opsmind.snapshot_logs (
    tenant_id uuid NOT NULL,
    snapshot_id uuid NOT NULL,
    id text NOT NULL,
    service text NOT NULL,
    at timestamptz NOT NULL,
    ingested_at timestamptz NOT NULL,
    level text NOT NULL,
    error_code text,
    revision text NOT NULL,
    message text NOT NULL,
    PRIMARY KEY (snapshot_id, id),
    FOREIGN KEY (tenant_id, snapshot_id) REFERENCES opsmind.snapshots (tenant_id, id)
);
CREATE INDEX ON opsmind.snapshot_logs (snapshot_id, service, at);
CREATE TABLE opsmind.snapshot_metrics (
    tenant_id uuid NOT NULL,
    snapshot_id uuid NOT NULL,
    service text NOT NULL,
    metric text NOT NULL,
    at timestamptz NOT NULL,
    value double precision NOT NULL,
    PRIMARY KEY (snapshot_id, service, metric, at),
    FOREIGN KEY (tenant_id, snapshot_id) REFERENCES opsmind.snapshots (tenant_id, id)
);
CREATE TABLE opsmind.snapshot_changes (
    tenant_id uuid NOT NULL,
    snapshot_id uuid NOT NULL,
    id text NOT NULL,
    service text NOT NULL,
    change_type text NOT NULL,
    revision text NOT NULL,
    started_at timestamptz NOT NULL,
    finished_at timestamptz NOT NULL,
    summary text NOT NULL,
    diff jsonb NOT NULL,
    PRIMARY KEY (snapshot_id, id),
    FOREIGN KEY (tenant_id, snapshot_id) REFERENCES opsmind.snapshots (tenant_id, id)
);

ALTER TABLE opsmind.incidents ADD COLUMN snapshot_id uuid,
    ADD FOREIGN KEY (tenant_id, snapshot_id) REFERENCES opsmind.snapshots (tenant_id, id);
ALTER TABLE opsmind.runs DROP CONSTRAINT runs_kind_check, ADD CONSTRAINT runs_kind_check
    CHECK (kind IN ('queue_diagnostic', 'evidence_collection'));

CREATE TABLE opsmind.capabilities (
    token_hash bytea PRIMARY KEY,
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    snapshot_id uuid NOT NULL,
    services text[] NOT NULL,
    expires_at timestamptz NOT NULL,
    FOREIGN KEY (tenant_id, run_id) REFERENCES opsmind.runs (tenant_id, id),
    FOREIGN KEY (tenant_id, snapshot_id) REFERENCES opsmind.snapshots (tenant_id, id)
);
-- One row per tool call, with its result. The key is the same for a repeated question.
CREATE TABLE opsmind.evidence (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    snapshot_id uuid NOT NULL,
    number integer NOT NULL,
    class text NOT NULL
        CHECK (class IN ('observation', 'change', 'guidance', 'historical', 'operator')),
    tool text NOT NULL,
    request jsonb NOT NULL,
    status text NOT NULL CHECK (status IN ('ok', 'empty', 'unavailable', 'error')),
    result jsonb NOT NULL,
    fingerprint text NOT NULL,
    duration_ms integer NOT NULL,
    collected_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, number),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, run_id) REFERENCES opsmind.runs (tenant_id, id),
    FOREIGN KEY (tenant_id, snapshot_id) REFERENCES opsmind.snapshots (tenant_id, id)
);

-- The evidence server knows only a token. It cannot list capabilities or invent a scope.
CREATE FUNCTION opsmind.resolve_capability(p_hash bytea)
RETURNS TABLE (o_tenant uuid, o_snapshot uuid, o_services text[])
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT tenant_id, snapshot_id, services FROM opsmind.capabilities
    WHERE token_hash = p_hash AND expires_at > now()
$$;
REVOKE ALL ON FUNCTION opsmind.resolve_capability FROM PUBLIC;
GRANT EXECUTE ON FUNCTION opsmind.resolve_capability TO opsmind_reader;

GRANT USAGE ON SCHEMA opsmind TO opsmind_reader;
GRANT SELECT ON opsmind.snapshots, opsmind.snapshot_logs, opsmind.snapshot_metrics,
    opsmind.snapshot_changes TO opsmind_reader;
GRANT SELECT ON opsmind.snapshots, opsmind.evidence TO opsmind_app, opsmind_worker;
GRANT INSERT ON opsmind.evidence TO opsmind_worker;
GRANT SELECT, INSERT, DELETE ON opsmind.capabilities TO opsmind_worker;
"""


def upgrade() -> None:
    op.execute(TABLES)
    for table in ("capabilities", "evidence"):
        op.execute(f"ALTER TABLE opsmind.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_only ON opsmind.{table} USING ({TENANT})")
    for table, column in (
        ("snapshots", "id"),
        ("snapshot_logs", "snapshot_id"),
        ("snapshot_metrics", "snapshot_id"),
        ("snapshot_changes", "snapshot_id"),
    ):
        op.execute(f"ALTER TABLE opsmind.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_only ON opsmind.{table} USING ({TENANT})")
        # The evidence server is limited to the one snapshot of its run as well.
        op.execute(
            f"CREATE POLICY one_snapshot ON opsmind.{table} AS RESTRICTIVE FOR SELECT "
            f"TO opsmind_reader USING ({column} = {SNAPSHOT})"
        )


def downgrade() -> None:
    raise NotImplementedError("this would delete evidence; restore a backup instead")
