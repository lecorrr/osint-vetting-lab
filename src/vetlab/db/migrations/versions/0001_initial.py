"""Initial schema: users, cases, consent, screening results, findings, registers, audit log.

Revision ID: 0001
Revises:
Create Date: 2026-12-17
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = r"""
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE users (
    id uuid PRIMARY KEY,
    username text NOT NULL UNIQUE CHECK (username ~ '^[a-z][a-z0-9._-]{2,63}$'),
    role text NOT NULL CHECK (role IN ('analyst', 'supervisor')),
    key_hash text NOT NULL UNIQUE CHECK (key_hash ~ '^[0-9a-f]{64}$'),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL
);

-- Bulk sources are imported into snapshots; screening reads the active one.
CREATE TABLE source_snapshots (
    id uuid PRIMARY KEY,
    source text NOT NULL CHECK (source IN ('opensanctions', 'ua_edr')),
    file_name text NOT NULL,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    records integer NOT NULL DEFAULT 0,
    status text NOT NULL CHECK (status IN ('loading', 'active', 'superseded', 'failed')),
    started_at timestamptz NOT NULL,
    activated_at timestamptz
);
CREATE UNIQUE INDEX one_active_snapshot_per_source ON source_snapshots (source)
    WHERE status = 'active';

CREATE TABLE os_entities (
    snapshot_id uuid NOT NULL REFERENCES source_snapshots (id) ON DELETE CASCADE,
    entity_id text NOT NULL,
    schema text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('sanctioned', 'pep', 'other')),
    name text NOT NULL,
    aliases text[] NOT NULL,
    birth_dates text[] NOT NULL,
    countries text[] NOT NULL,
    identifiers text[] NOT NULL,
    sanctions text[] NOT NULL,
    program_ids text[] NOT NULL,
    datasets text[] NOT NULL,
    first_seen text NOT NULL,
    last_seen text NOT NULL,
    last_change text NOT NULL,
    PRIMARY KEY (snapshot_id, entity_id)
);

-- One row per name or alias, folded for trigram search.
CREATE TABLE os_names (
    snapshot_id uuid NOT NULL,
    entity_id text NOT NULL,
    person boolean NOT NULL,
    name text NOT NULL,
    folded text NOT NULL,
    FOREIGN KEY (snapshot_id, entity_id) REFERENCES os_entities ON DELETE CASCADE
);
CREATE INDEX os_names_folded ON os_names USING gin (folded gin_trgm_ops);
CREATE INDEX os_names_entity ON os_names (snapshot_id, entity_id);

CREATE TABLE edr_companies (
    snapshot_id uuid NOT NULL REFERENCES source_snapshots (id) ON DELETE CASCADE,
    edrpou char(8) NOT NULL,
    name text NOT NULL,
    short_name text,
    legal_form text,
    status text,
    registration text,
    registered_on date,
    capital_uah numeric,
    executive_power text,
    beneficiary_absence text,
    folded text NOT NULL,
    PRIMARY KEY (snapshot_id, edrpou)
);
CREATE INDEX edr_companies_folded ON edr_companies USING gin (folded gin_trgm_ops);

CREATE TABLE edr_roles (
    snapshot_id uuid NOT NULL,
    edrpou char(8) NOT NULL,
    seq integer NOT NULL,
    kind text NOT NULL CHECK (kind IN ('founder', 'beneficiary', 'signer', 'member')),
    name text NOT NULL,
    folded text NOT NULL,
    raw text NOT NULL,
    citizenship text,
    code char(8),
    share_uah numeric,
    share_percent numeric,
    position text,
    PRIMARY KEY (snapshot_id, edrpou, seq),
    FOREIGN KEY (snapshot_id, edrpou) REFERENCES edr_companies ON DELETE CASCADE
);
CREATE INDEX edr_roles_folded ON edr_roles USING gin (folded gin_trgm_ops);
CREATE INDEX edr_roles_code ON edr_roles (snapshot_id, code) WHERE code IS NOT NULL;

CREATE TABLE cases (
    id uuid PRIMARY KEY,
    reference text NOT NULL UNIQUE,
    position text NOT NULL,
    purpose text NOT NULL,
    legal_basis text NOT NULL,
    owner_id uuid NOT NULL REFERENCES users (id),
    status text NOT NULL CHECK (status IN ('open', 'screened', 'approved')),
    retention_until date NOT NULL,
    created_at timestamptz NOT NULL,
    approved_by uuid REFERENCES users (id),
    approved_at timestamptz,
    CHECK ((status = 'approved') = (approved_by IS NOT NULL AND approved_at IS NOT NULL))
);
CREATE INDEX cases_owner ON cases (owner_id);
CREATE INDEX cases_retention ON cases (retention_until);

CREATE TABLE subjects (
    case_id uuid PRIMARY KEY REFERENCES cases (id) ON DELETE CASCADE,
    surname text NOT NULL,
    given_name text NOT NULL,
    patronymic text,
    surname_latin text,
    given_name_latin text,
    birth_date date NOT NULL,
    citizenships text[] NOT NULL,
    declared_no_interests boolean NOT NULL
);

CREATE TABLE claims (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    organisation text NOT NULL,
    country char(2) NOT NULL,
    registration_number text,
    role text NOT NULL CHECK (role IN ('employee', 'director', 'founder', 'beneficial_owner')),
    position_title text,
    start_date date NOT NULL,
    end_date date,
    CHECK (end_date IS NULL OR end_date >= start_date)
);
CREATE INDEX claims_case ON claims (case_id);

CREATE TABLE screenings (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    run_by uuid NOT NULL REFERENCES users (id),
    started_at timestamptz NOT NULL,
    finished_at timestamptz NOT NULL,
    sources jsonb NOT NULL
);
CREATE INDEX screenings_case ON screenings (case_id, started_at);

-- Evidence files live in a content-addressed store; this is their catalogue.
CREATE TABLE evidence (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    media_type text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('api_response', 'register_record', 'document')),
    source text NOT NULL,
    locator text NOT NULL,
    retrieved_at timestamptz NOT NULL,
    screening_id uuid REFERENCES screenings (id) ON DELETE SET NULL,
    snapshot_id uuid REFERENCES source_snapshots (id) ON DELETE SET NULL,
    description text NOT NULL
);
CREATE INDEX evidence_case ON evidence (case_id);
CREATE INDEX evidence_sha256 ON evidence (sha256);

CREATE TABLE consents (
    case_id uuid PRIMARY KEY REFERENCES cases (id) ON DELETE CASCADE,
    given_on date NOT NULL,
    scopes text[] NOT NULL CHECK (cardinality(scopes) > 0),
    document_id uuid REFERENCES evidence (id) ON DELETE SET NULL,
    recorded_by uuid NOT NULL REFERENCES users (id),
    recorded_at timestamptz NOT NULL,
    withdrawn_at timestamptz
);

CREATE TABLE matches (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    screening_id uuid NOT NULL REFERENCES screenings (id) ON DELETE CASCADE,
    parent_id uuid REFERENCES matches (id) ON DELETE CASCADE,
    source text NOT NULL,
    target text NOT NULL CHECK (target IN ('person', 'organisation')),
    record_ref text NOT NULL,
    record jsonb NOT NULL,
    link jsonb NOT NULL,
    score numeric(4, 3) NOT NULL CHECK (score BETWEEN 0 AND 1),
    band text NOT NULL CHECK (band IN ('strong', 'possible', 'weak')),
    reasons jsonb NOT NULL,
    evidence_id uuid NOT NULL REFERENCES evidence (id),
    status text NOT NULL CHECK (status IN ('pending', 'confirmed', 'rejected')),
    decided_by uuid REFERENCES users (id),
    decided_at timestamptz,
    decision_note text,
    CHECK ((status = 'pending') = (decided_by IS NULL AND decided_at IS NULL))
);
CREATE INDEX matches_screening ON matches (screening_id);
CREATE INDEX matches_case ON matches (case_id);

CREATE TABLE checks (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    screening_id uuid NOT NULL REFERENCES screenings (id) ON DELETE CASCADE,
    claim_id uuid REFERENCES claims (id) ON DELETE SET NULL,
    match_id uuid REFERENCES matches (id) ON DELETE CASCADE,
    outcome text NOT NULL CHECK (outcome IN ('confirmed', 'discrepancy', 'not_verifiable')),
    code text NOT NULL,
    severity text CHECK (severity IN ('low', 'medium', 'high')),
    details jsonb NOT NULL,
    evidence_id uuid REFERENCES evidence (id)
);
CREATE INDEX checks_screening ON checks (screening_id);

CREATE TABLE findings (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    category text NOT NULL,
    title_uk text NOT NULL,
    title_en text NOT NULL,
    statement_uk text NOT NULL,
    statement_en text NOT NULL,
    reliability char(1) NOT NULL CHECK (reliability IN ('A', 'B', 'C', 'D', 'E', 'F')),
    credibility smallint NOT NULL CHECK (credibility BETWEEN 1 AND 6),
    likelihood smallint NOT NULL CHECK (likelihood BETWEEN 1 AND 5),
    impact smallint NOT NULL CHECK (impact BETWEEN 1 AND 5),
    match_id uuid REFERENCES matches (id) ON DELETE SET NULL,
    check_id uuid REFERENCES checks (id) ON DELETE SET NULL,
    created_by uuid NOT NULL REFERENCES users (id),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX findings_case ON findings (case_id);

CREATE TABLE finding_evidence (
    finding_id uuid NOT NULL REFERENCES findings (id) ON DELETE CASCADE,
    evidence_id uuid NOT NULL REFERENCES evidence (id) ON DELETE CASCADE,
    PRIMARY KEY (finding_id, evidence_id)
);

-- Who did what, as a hash chain. Details hold ids and counts, never names, so the log can
-- outlive the cases it mentions.
CREATE TABLE audit_log (
    id bigserial PRIMARY KEY,
    at timestamptz NOT NULL,
    actor_id uuid REFERENCES users (id),
    action text NOT NULL,
    case_id uuid,
    details jsonb NOT NULL,
    prev_hash text NOT NULL,
    hash text NOT NULL UNIQUE
);
CREATE INDEX audit_log_case ON audit_log (case_id);

CREATE FUNCTION audit_log_is_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only';
END
$$;
CREATE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_is_append_only();
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_log_is_append_only();

-- deploy/postgres/roles.sql grants the application role data access by default; the
-- audit log gets reading and appending only.
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'vetlab_app') THEN
        REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM vetlab_app;
    END IF;
END
$$;
"""

DROP = """
DROP TABLE finding_evidence, findings, checks, matches, consents, evidence, screenings, claims,
    subjects, cases, edr_roles, edr_companies, os_names, os_entities, source_snapshots, users,
    audit_log CASCADE;
DROP FUNCTION audit_log_is_append_only();
"""


def upgrade() -> None:
    op.execute(SCHEMA)


def downgrade() -> None:
    op.execute(DROP)
