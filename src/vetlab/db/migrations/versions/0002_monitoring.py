"""Monitoring: declared emails and profiles, watches, runs, hits, page captures.

Only additions, so the 0.1 code still runs against this schema while a deploy is in
progress: new columns have defaults, new tables are separate, and the widened CHECKs accept
everything they accepted before.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-18
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

SCHEMA = r"""
ALTER TABLE subjects
    ADD COLUMN emails text[] NOT NULL DEFAULT '{}',
    ADD COLUMN profiles text[] NOT NULL DEFAULT '{}';

ALTER TABLE matches DROP CONSTRAINT matches_target_check,
    ADD CONSTRAINT matches_target_check CHECK (target IN ('person', 'organisation', 'email'));

ALTER TABLE evidence DROP CONSTRAINT evidence_kind_check,
    ADD CONSTRAINT evidence_kind_check CHECK (
        kind IN ('api_response', 'register_record', 'document', 'page_screenshot', 'page_html')
    );

-- One watch per case: which sources to read and how often, until when.
CREATE TABLE watches (
    case_id uuid PRIMARY KEY REFERENCES cases (id) ON DELETE CASCADE,
    sources text[] NOT NULL CHECK (cardinality(sources) > 0),
    interval_hours integer NOT NULL CHECK (interval_hours BETWEEN 1 AND 720),
    ends_on date NOT NULL,
    active boolean NOT NULL,
    next_run_at timestamptz NOT NULL,
    last_run_at timestamptz,
    stopped_reason text,
    created_by uuid NOT NULL REFERENCES users (id),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX watches_due ON watches (next_run_at) WHERE active;

CREATE TABLE monitor_runs (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    run_by uuid REFERENCES users (id),
    started_at timestamptz NOT NULL,
    finished_at timestamptz NOT NULL,
    period_from timestamptz NOT NULL,
    period_to timestamptz NOT NULL,
    sources jsonb NOT NULL,
    CHECK (period_from <= period_to)
);
CREATE INDEX monitor_runs_case ON monitor_runs (case_id, started_at);

-- A hit is one item (article, post, feed entry) that mentions the candidate or one of
-- their confirmed organisations. The same item is never recorded twice for a case.
CREATE TABLE hits (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    run_id uuid NOT NULL REFERENCES monitor_runs (id) ON DELETE CASCADE,
    source text NOT NULL,
    item_ref text NOT NULL,
    url text,
    title text NOT NULL,
    published_at timestamptz,
    snippet text NOT NULL,
    target text NOT NULL CHECK (target IN ('person', 'organisation')),
    matched text NOT NULL,
    score numeric(4, 3) NOT NULL CHECK (score BETWEEN 0 AND 1),
    band text NOT NULL CHECK (band IN ('strong', 'possible', 'weak')),
    reasons jsonb NOT NULL,
    evidence_id uuid NOT NULL REFERENCES evidence (id),
    status text NOT NULL CHECK (status IN ('pending', 'relevant', 'irrelevant')),
    decided_by uuid REFERENCES users (id),
    decided_at timestamptz,
    decision_note text,
    UNIQUE (case_id, source, item_ref),
    CHECK ((status = 'pending') = (decided_by IS NULL AND decided_at IS NULL))
);
CREATE INDEX hits_pending ON hits (case_id) WHERE status = 'pending';

-- A page saved as evidence: our own screenshot and HTML, and the archive's copy if any.
CREATE TABLE captures (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    url text NOT NULL,
    final_url text NOT NULL,
    title text NOT NULL,
    http_status integer,
    complete boolean NOT NULL,
    truncated boolean NOT NULL,
    refused_requests integer NOT NULL CHECK (refused_requests >= 0),
    screenshot_id uuid NOT NULL REFERENCES evidence (id),
    html_id uuid NOT NULL REFERENCES evidence (id),
    hit_id uuid REFERENCES hits (id) ON DELETE SET NULL,
    archive_state text NOT NULL
        CHECK (archive_state IN ('none', 'existing', 'pending', 'saved', 'failed')),
    archive_job text,
    archive_url text,
    archived_at timestamptz,
    archive_note text,
    requested_by uuid NOT NULL REFERENCES users (id),
    captured_at timestamptz NOT NULL,
    CHECK ((archive_state = 'pending') = (archive_job IS NOT NULL)),
    CHECK ((archive_state IN ('existing', 'saved')) = (archive_url IS NOT NULL))
);
CREATE INDEX captures_case ON captures (case_id);
CREATE INDEX captures_archive_pending ON captures (captured_at) WHERE archive_state = 'pending';

ALTER TABLE findings ADD COLUMN hit_id uuid REFERENCES hits (id) ON DELETE SET NULL;
"""

DROP = r"""
ALTER TABLE findings DROP COLUMN hit_id;
DROP TABLE captures, hits, monitor_runs, watches;
DELETE FROM evidence WHERE kind IN ('page_screenshot', 'page_html');
DELETE FROM matches WHERE target = 'email';
ALTER TABLE evidence DROP CONSTRAINT evidence_kind_check,
    ADD CONSTRAINT evidence_kind_check
        CHECK (kind IN ('api_response', 'register_record', 'document'));
ALTER TABLE matches DROP CONSTRAINT matches_target_check,
    ADD CONSTRAINT matches_target_check CHECK (target IN ('person', 'organisation'));
ALTER TABLE subjects DROP COLUMN profiles, DROP COLUMN emails;
"""


def upgrade() -> None:
    op.execute(SCHEMA)


def downgrade() -> None:
    op.execute(DROP)
