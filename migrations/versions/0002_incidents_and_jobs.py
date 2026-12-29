"""Accounts, incidents, runs, the job queue and audit events.

Business tables use row-level security keyed on `opsmind.tenant_id`, which is set for one
transaction at a time. Without it, no rows are visible. Foreign keys include the tenant, so a
row cannot refer to another tenant's data even if application code is wrong.
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TENANT_TABLES = ("services", "incidents", "runs", "jobs", "run_events", "idempotency_keys")

TABLES = """
CREATE TABLE opsmind.tenants (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,40}$'),
    name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE opsmind.users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email text NOT NULL UNIQUE CHECK (email = lower(email)),
    password_hash text NOT NULL,
    disabled_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE opsmind.memberships (
    tenant_id uuid NOT NULL REFERENCES opsmind.tenants,
    user_id uuid NOT NULL REFERENCES opsmind.users,
    role text NOT NULL CHECK (role IN ('viewer', 'investigator', 'approver', 'admin')),
    PRIMARY KEY (tenant_id, user_id, role)
);
CREATE INDEX ON opsmind.memberships (user_id);
CREATE TABLE opsmind.sessions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    token_hash bytea NOT NULL UNIQUE,
    user_id uuid NOT NULL REFERENCES opsmind.users,
    tenant_id uuid NOT NULL REFERENCES opsmind.tenants,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz
);
CREATE TABLE opsmind.login_failures (
    subject_hash bytea NOT NULL,
    at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON opsmind.login_failures (subject_hash, at);

CREATE TABLE opsmind.services (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES opsmind.tenants,
    name text NOT NULL,
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, name)
);
CREATE TABLE opsmind.incidents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    service_id uuid NOT NULL,
    title text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    description text NOT NULL CHECK (length(description) BETWEEN 1 AND 4000),
    environment text NOT NULL CHECK (environment = 'simulation'),
    reported_severity text NOT NULL CHECK (reported_severity IN ('sev1', 'sev2', 'sev3', 'sev4')),
    window_start timestamptz NOT NULL,
    window_end timestamptz NOT NULL,
    created_by uuid NOT NULL REFERENCES opsmind.users,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (window_start < window_end),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, service_id) REFERENCES opsmind.services (tenant_id, id)
);
CREATE INDEX ON opsmind.incidents (tenant_id, created_at DESC, id DESC);
CREATE TABLE opsmind.runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    incident_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('queue_diagnostic')),
    thread_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    status text NOT NULL DEFAULT 'queued' CHECK (status IN
        ('queued', 'running', 'waiting_approval', 'completed', 'partial', 'failed', 'cancelled')),
    stop_reason text,
    last_seq integer NOT NULL DEFAULT 0,
    requested_by uuid NOT NULL REFERENCES opsmind.users,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, incident_id) REFERENCES opsmind.incidents (tenant_id, id)
);
CREATE INDEX ON opsmind.runs (tenant_id, incident_id, created_at DESC);
CREATE UNIQUE INDEX one_active_run_per_incident ON opsmind.runs (incident_id)
    WHERE status IN ('queued', 'running', 'waiting_approval');
CREATE TABLE opsmind.jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL UNIQUE,
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'done', 'failed', 'cancelled')),
    attempts integer NOT NULL DEFAULT 0,
    max_attempts integer NOT NULL DEFAULT 3,
    -- Goes up with every claim, so writes from a worker that lost its lease can be refused.
    fencing_token bigint NOT NULL DEFAULT 0,
    lease_until timestamptz,
    worker text,
    cancel_requested boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, run_id) REFERENCES opsmind.runs (tenant_id, id)
);
CREATE INDEX ON opsmind.jobs (created_at) WHERE status IN ('queued', 'running');
CREATE TABLE opsmind.run_events (
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    seq integer NOT NULL,
    effect_key text NOT NULL,
    component text NOT NULL,
    type text NOT NULL,
    summary text NOT NULL CHECK (length(summary) <= 500),
    at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, seq),
    UNIQUE (run_id, effect_key),
    FOREIGN KEY (tenant_id, run_id) REFERENCES opsmind.runs (tenant_id, id)
);
CREATE TABLE opsmind.idempotency_keys (
    tenant_id uuid NOT NULL REFERENCES opsmind.tenants,
    user_id uuid NOT NULL REFERENCES opsmind.users,
    operation text NOT NULL,
    key text NOT NULL,
    request_hash bytea NOT NULL,
    resource_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, user_id, operation, key)
);
CREATE TABLE opsmind.audit_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at timestamptz NOT NULL DEFAULT now(),
    tenant_id uuid,
    actor_id uuid,
    action text NOT NULL,
    resource_id uuid,
    outcome text NOT NULL,
    request_id text
);
"""

# The only cross-tenant power the worker has: take the next job. It returns identifiers, no data.
CLAIM_JOB = """
CREATE FUNCTION opsmind.claim_job(p_worker text, p_lease_seconds integer)
RETURNS TABLE (o_job uuid, o_tenant uuid, o_run uuid, o_token bigint, o_attempt integer)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    j opsmind.jobs%ROWTYPE;
    s integer;
BEGIN
    LOOP
        SELECT * INTO j FROM opsmind.jobs
        WHERE status = 'queued' OR (status = 'running' AND lease_until < now())
        ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED;
        IF NOT FOUND THEN RETURN; END IF;
        EXIT WHEN j.attempts < j.max_attempts;
        -- Workers kept dying on this job. Stop retrying and say so.
        UPDATE opsmind.jobs SET status = 'failed', lease_until = NULL WHERE id = j.id;
        UPDATE opsmind.runs SET status = 'failed', stop_reason = 'attempts_exhausted',
            finished_at = now(), last_seq = last_seq + 1 WHERE id = j.run_id
            RETURNING last_seq INTO s;
        INSERT INTO opsmind.run_events
            (tenant_id, run_id, seq, effect_key, component, type, summary)
        VALUES (j.tenant_id, j.run_id, s, 'finished', 'queue', 'run_failed',
            'Stopped: the worker was lost too many times.');
    END LOOP;
    RETURN QUERY UPDATE opsmind.jobs SET status = 'running', attempts = attempts + 1,
        fencing_token = fencing_token + 1, worker = p_worker,
        lease_until = now() + make_interval(secs => p_lease_seconds)
    WHERE id = j.id RETURNING id, tenant_id, run_id, fencing_token, attempts;
END $$;
REVOKE ALL ON FUNCTION opsmind.claim_job FROM PUBLIC;
GRANT EXECUTE ON FUNCTION opsmind.claim_job TO opsmind_worker;
"""

GRANTS = """
GRANT SELECT ON opsmind.tenants, opsmind.users, opsmind.memberships TO opsmind_app;
GRANT SELECT, INSERT ON opsmind.sessions TO opsmind_app;
GRANT UPDATE (revoked_at) ON opsmind.sessions TO opsmind_app;
GRANT SELECT, INSERT, DELETE ON opsmind.login_failures TO opsmind_app;
GRANT SELECT ON opsmind.services TO opsmind_app;
GRANT SELECT, INSERT ON opsmind.incidents, opsmind.runs, opsmind.jobs, opsmind.run_events
    TO opsmind_app;
GRANT UPDATE (status, stop_reason, last_seq, finished_at) ON opsmind.runs TO opsmind_app;
GRANT UPDATE (status, cancel_requested) ON opsmind.jobs TO opsmind_app;
GRANT SELECT, INSERT ON opsmind.idempotency_keys TO opsmind_app;
GRANT UPDATE (resource_id) ON opsmind.idempotency_keys TO opsmind_app;
-- Insert only: the API can neither read nor rewrite the audit trail.
GRANT INSERT ON opsmind.audit_events TO opsmind_app;

GRANT USAGE ON SCHEMA opsmind TO opsmind_worker;
GRANT SELECT ON opsmind.alembic_version, opsmind.services, opsmind.incidents, opsmind.runs,
    opsmind.jobs, opsmind.run_events TO opsmind_worker;
GRANT UPDATE (status, stop_reason, last_seq, started_at, finished_at) ON opsmind.runs
    TO opsmind_worker;
GRANT UPDATE (status, lease_until, attempts) ON opsmind.jobs TO opsmind_worker;
GRANT INSERT ON opsmind.run_events TO opsmind_worker;
"""


def upgrade() -> None:
    op.execute(TABLES)
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE opsmind.{table} ENABLE ROW LEVEL SECURITY")
        # A missing or empty setting becomes NULL, which matches no row.
        op.execute(
            f"CREATE POLICY tenant_only ON opsmind.{table} USING "
            "(tenant_id = nullif(current_setting('opsmind.tenant_id', true), '')::uuid)"
        )
    op.execute(CLAIM_JOB)
    op.execute(GRANTS)


def downgrade() -> None:
    raise NotImplementedError("this would delete incidents; restore a backup instead")
