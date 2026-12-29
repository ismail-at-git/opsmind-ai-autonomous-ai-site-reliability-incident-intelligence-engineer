"""Proposals, decisions, simulated changes and reviewed incidents."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

TENANT = "tenant_id = nullif(current_setting('opsmind.tenant_id', true), '')::uuid"

TABLES = """
ALTER TABLE opsmind.runs
    ADD COLUMN memory boolean NOT NULL DEFAULT true,
    ADD COLUMN recovery text NOT NULL DEFAULT 'not_attempted' CHECK (recovery IN
        ('not_attempted', 'observed_improvement', 'no_improvement', 'unknown'));
-- A waiting job has no worker. It continues after a decision, or by itself at wake_at.
ALTER TABLE opsmind.jobs ADD COLUMN wake_at timestamptz,
    DROP CONSTRAINT jobs_status_check, ADD CONSTRAINT jobs_status_check
    CHECK (status IN ('queued', 'running', 'waiting', 'done', 'failed', 'cancelled'));

CREATE TABLE opsmind.proposals (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL UNIQUE,
    version integer NOT NULL DEFAULT 1,
    digest text NOT NULL,
    body jsonb NOT NULL,
    requested_by uuid NOT NULL REFERENCES opsmind.users,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, run_id) REFERENCES opsmind.runs (tenant_id, id)
);
-- The primary key allows one decision per proposal, and nobody may change it afterwards.
CREATE TABLE opsmind.decisions (
    proposal_id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    decision text NOT NULL CHECK (decision IN ('approved', 'rejected')),
    digest text NOT NULL,
    comment text NOT NULL CHECK (length(comment) <= 1000),
    decided_by uuid NOT NULL REFERENCES opsmind.users,
    decided_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, proposal_id) REFERENCES opsmind.proposals (tenant_id, id)
);
-- What happened to the proposal. An applied change and its receipt are written together.
CREATE TABLE opsmind.receipts (
    proposal_id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('applied', 'not_applied')),
    reason text NOT NULL,
    measured jsonb,
    at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, proposal_id) REFERENCES opsmind.proposals (tenant_id, id)
);
-- Simulated changes. The recorded dataset itself is never altered.
CREATE TABLE opsmind.overlays (
    proposal_id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    incident_id uuid NOT NULL,
    service text NOT NULL,
    setting text NOT NULL,
    value text NOT NULL,
    UNIQUE (incident_id, service, setting),
    FOREIGN KEY (tenant_id, proposal_id) REFERENCES opsmind.proposals (tenant_id, id),
    FOREIGN KEY (tenant_id, incident_id) REFERENCES opsmind.incidents (tenant_id, id)
);
-- Lessons that a person has reviewed. `as_of` is the time of the incident, not of the review.
CREATE TABLE opsmind.episodes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    report_version integer NOT NULL,
    snapshot_id uuid NOT NULL,
    service text NOT NULL,
    as_of timestamptz NOT NULL,
    title text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    symptoms text NOT NULL CHECK (length(symptoms) BETWEEN 1 AND 1000),
    cause text NOT NULL CHECK (length(cause) BETWEEN 1 AND 1000),
    outcome text NOT NULL CHECK (length(outcome) BETWEEN 1 AND 1000),
    caveats text NOT NULL CHECK (length(caveats) <= 1000),
    reviewed_by uuid NOT NULL REFERENCES opsmind.users,
    reviewed_at timestamptz NOT NULL DEFAULT now(),
    revoked_by uuid REFERENCES opsmind.users,
    revoked_at timestamptz,
    FOREIGN KEY (tenant_id, run_id) REFERENCES opsmind.runs (tenant_id, id),
    FOREIGN KEY (run_id, report_version) REFERENCES opsmind.reports (run_id, version),
    FOREIGN KEY (tenant_id, snapshot_id) REFERENCES opsmind.snapshots (tenant_id, id)
);
CREATE UNIQUE INDEX one_active_episode_per_run ON opsmind.episodes (run_id)
    WHERE revoked_at IS NULL;

-- Lets the worker check an approver again just before acting, without reading any account.
CREATE FUNCTION opsmind.may_approve(p_tenant uuid, p_user uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (SELECT FROM opsmind.memberships m JOIN opsmind.users u ON u.id = m.user_id
        WHERE m.tenant_id = p_tenant AND m.user_id = p_user AND m.role = 'approver'
        AND u.disabled_at IS NULL)
$$;
REVOKE ALL ON FUNCTION opsmind.may_approve FROM PUBLIC;
GRANT EXECUTE ON FUNCTION opsmind.may_approve TO opsmind_worker;

GRANT SELECT ON opsmind.proposals, opsmind.decisions, opsmind.receipts
    TO opsmind_app, opsmind_worker;
GRANT INSERT ON opsmind.decisions TO opsmind_app;
GRANT INSERT ON opsmind.proposals, opsmind.receipts TO opsmind_worker;
GRANT UPDATE (measured) ON opsmind.receipts TO opsmind_worker;
GRANT SELECT, INSERT ON opsmind.overlays TO opsmind_worker;
GRANT SELECT ON opsmind.snapshot_metrics, opsmind.snapshot_changes TO opsmind_worker;
GRANT SELECT, INSERT ON opsmind.episodes TO opsmind_app;
GRANT UPDATE (revoked_by, revoked_at) ON opsmind.episodes TO opsmind_app;
GRANT SELECT ON opsmind.episodes TO opsmind_reader;
GRANT UPDATE (recovery) ON opsmind.runs TO opsmind_worker;
GRANT UPDATE (wake_at) ON opsmind.jobs TO opsmind_worker;
"""

CLAIM_JOB = """
CREATE OR REPLACE FUNCTION opsmind.claim_job(p_worker text, p_lease_seconds integer)
RETURNS TABLE (o_job uuid, o_tenant uuid, o_run uuid, o_token bigint, o_attempt integer)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    j opsmind.jobs%ROWTYPE;
    s integer;
BEGIN
    LOOP
        SELECT * INTO j FROM opsmind.jobs
        WHERE status = 'queued' OR (status = 'running' AND lease_until < now())
            OR (status = 'waiting' AND wake_at <= now())
        ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED;
        IF NOT FOUND THEN RETURN; END IF;
        EXIT WHEN j.attempts < j.max_attempts;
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
"""


def upgrade() -> None:
    op.execute(TABLES)
    op.execute(CLAIM_JOB)
    for table in ("proposals", "decisions", "receipts", "overlays", "episodes"):
        op.execute(f"ALTER TABLE opsmind.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_only ON opsmind.{table} USING ({TENANT})")


def downgrade() -> None:
    raise NotImplementedError("this would delete decisions; restore a backup instead")
