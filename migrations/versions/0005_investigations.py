"""Investigations: AI calls, hypotheses, claims and reports."""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TENANT = "tenant_id = nullif(current_setting('opsmind.tenant_id', true), '')::uuid"

TABLES = """
ALTER TABLE opsmind.runs DROP CONSTRAINT runs_kind_check, ADD CONSTRAINT runs_kind_check
    CHECK (kind IN ('queue_diagnostic', 'evidence_collection', 'investigation'));
ALTER TABLE opsmind.runs
    ADD COLUMN profile text NOT NULL DEFAULT 'roles' CHECK (profile IN ('roles', 'single')),
    ADD COLUMN diagnosis text CHECK (diagnosis IN ('probable_cause', 'inconclusive'));

-- Written before each call and completed after it. A row that stays 'started' belongs to a call
-- whose result was lost, so its cost is unknown rather than zero.
CREATE TABLE opsmind.model_calls (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    purpose text NOT NULL,
    prompt_version text NOT NULL,
    provider text NOT NULL,
    requested_model text NOT NULL,
    actual_model text,
    outcome text NOT NULL DEFAULT 'started',
    reserved_tokens integer NOT NULL,
    input_tokens integer,
    output_tokens integer,
    duration_ms integer,
    started_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, run_id) REFERENCES opsmind.runs (tenant_id, id)
);
CREATE INDEX ON opsmind.model_calls (run_id);

CREATE TABLE opsmind.hypotheses (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    label text NOT NULL,
    title text NOT NULL,
    mechanism text NOT NULL,
    change_id text,
    confidence text NOT NULL
        CHECK (confidence IN ('insufficient', 'tentative', 'supported_probable')),
    UNIQUE (run_id, label),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, run_id) REFERENCES opsmind.runs (tenant_id, id)
);
-- A claim that names evidence which does not exist keeps its text, but has no link.
CREATE TABLE opsmind.claims (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    hypothesis_id uuid,
    evidence_id uuid,
    label text NOT NULL,
    statement text NOT NULL,
    quote text NOT NULL,
    relation text NOT NULL CHECK (relation IN ('supports', 'contradicts')),
    holds boolean NOT NULL,
    UNIQUE (run_id, label),
    CHECK (evidence_id IS NOT NULL OR NOT holds),
    FOREIGN KEY (tenant_id, run_id) REFERENCES opsmind.runs (tenant_id, id),
    FOREIGN KEY (tenant_id, hypothesis_id) REFERENCES opsmind.hypotheses (tenant_id, id),
    FOREIGN KEY (tenant_id, evidence_id) REFERENCES opsmind.evidence (tenant_id, id)
);
-- A new version is added; an old one is never changed.
CREATE TABLE opsmind.reports (
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    version integer NOT NULL,
    body jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, version),
    FOREIGN KEY (tenant_id, run_id) REFERENCES opsmind.runs (tenant_id, id)
);

GRANT SELECT ON opsmind.model_calls, opsmind.hypotheses, opsmind.claims, opsmind.reports
    TO opsmind_app;
GRANT SELECT, INSERT ON opsmind.model_calls, opsmind.hypotheses, opsmind.claims, opsmind.reports
    TO opsmind_worker;
GRANT UPDATE (actual_model, outcome, input_tokens, output_tokens, duration_ms)
    ON opsmind.model_calls TO opsmind_worker;
GRANT UPDATE (diagnosis) ON opsmind.runs TO opsmind_worker;
"""


def upgrade() -> None:
    op.execute(TABLES)
    for table in ("model_calls", "hypotheses", "claims", "reports"):
        op.execute(f"ALTER TABLE opsmind.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_only ON opsmind.{table} USING ({TENANT})")


def downgrade() -> None:
    raise NotImplementedError("this would delete investigations; restore a backup instead")
