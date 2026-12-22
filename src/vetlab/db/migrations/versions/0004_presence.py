"""Online presence: usernames and websites, what records say about the websites, and the
log of searches the analyst ran by hand.

Only additions, so the 0.4 code still runs against this schema while a deploy is in
progress: new tables, a new nullable column, and a CHECK on match targets that accepts
everything it did.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-22
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

SCHEMA = r"""
ALTER TABLE matches DROP CONSTRAINT matches_target_check,
    ADD CONSTRAINT matches_target_check
        CHECK (target IN ('person', 'organisation', 'email', 'account'));

-- The website of a stated employer, as the candidate gave it.
ALTER TABLE claims ADD COLUMN website text CHECK (length(website) BETWEEN 4 AND 253);

-- A username or website the vetting looks at. The candidate declared it, or the analyst
-- found it and says where.
CREATE TABLE identifiers (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('username', 'domain')),
    value text NOT NULL CHECK (length(value) BETWEEN 1 AND 253),
    origin text NOT NULL CHECK (origin IN ('declared', 'found')),
    note text CHECK (length(note) BETWEEN 3 AND 2000),
    added_by uuid NOT NULL REFERENCES users (id),
    added_at timestamptz NOT NULL,
    UNIQUE (case_id, kind, value),
    CHECK (origin = 'declared' OR note IS NOT NULL)
);
CREATE INDEX identifiers_case ON identifiers (case_id);

-- What the registry, the certificate logs and the archive said about a website when the
-- case was screened. A column left null was not consulted.
CREATE TABLE website_records (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    screening_id uuid NOT NULL REFERENCES screenings (id) ON DELETE CASCADE,
    identifier_id uuid NOT NULL REFERENCES identifiers (id) ON DELETE CASCADE,
    domain text NOT NULL,
    registration jsonb,
    registration_evidence_id uuid REFERENCES evidence (id),
    certificates jsonb,
    certificates_evidence_id uuid REFERENCES evidence (id),
    archive jsonb,
    archive_evidence_id uuid REFERENCES evidence (id),
    UNIQUE (screening_id, identifier_id)
);
CREATE INDEX website_records_screening ON website_records (screening_id);

-- Searches the analyst ran by hand: on which engine or platform, the query or address,
-- and whether anything relevant came of it, which then needs a note.
CREATE TABLE search_log (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('search', 'profile')),
    target text NOT NULL CHECK (target ~ '^[a-z]{2,20}$'),
    query text NOT NULL CHECK (length(query) BETWEEN 1 AND 2048),
    plan_key text CHECK (plan_key ~ '^[0-9a-f]{16}$'),
    outcome text NOT NULL CHECK (outcome IN ('nothing_relevant', 'relevant')),
    note text CHECK (length(note) BETWEEN 3 AND 2000),
    run_by uuid NOT NULL REFERENCES users (id),
    run_at timestamptz NOT NULL,
    CHECK (outcome = 'nothing_relevant' OR note IS NOT NULL)
);
CREATE INDEX search_log_case ON search_log (case_id, run_at);
"""

DROP = r"""
DROP TABLE search_log, website_records, identifiers;
ALTER TABLE claims DROP COLUMN website;
DELETE FROM matches WHERE target = 'account';
ALTER TABLE matches DROP CONSTRAINT matches_target_check,
    ADD CONSTRAINT matches_target_check CHECK (target IN ('person', 'organisation', 'email'));
"""


def upgrade() -> None:
    op.execute(SCHEMA)


def downgrade() -> None:
    op.execute(DROP)
