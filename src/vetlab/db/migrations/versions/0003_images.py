"""Images: files added to a case, what their metadata says, and the reference library.

Only additions, so the 0.2 code still runs against this schema while a deploy is in
progress: new tables, a new nullable column, and a CHECK that accepts everything it did.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-18
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

SCHEMA = r"""
ALTER TABLE evidence DROP CONSTRAINT evidence_kind_check,
    ADD CONSTRAINT evidence_kind_check CHECK (
        kind IN ('api_response', 'register_record', 'document', 'page_screenshot', 'page_html',
                 'image', 'image_preview')
    );

-- An image in a case: the file as received (evidence), a preview re-encoded by the
-- inspector, the thumbnail the file carried, what the metadata says and what of it stands
-- out. Like a hit, each image is judged relevant or not, with a reason.
CREATE TABLE images (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    evidence_id uuid NOT NULL REFERENCES evidence (id),
    preview_id uuid NOT NULL REFERENCES evidence (id),
    thumbnail_id uuid REFERENCES evidence (id),
    provenance text NOT NULL CHECK (provenance IN ('submitted', 'found_online', 'other')),
    depicts text NOT NULL
        CHECK (depicts IN ('document', 'place', 'object', 'person', 'other')),
    source_url text CHECK (length(source_url) <= 2048),
    note text NOT NULL CHECK (length(note) BETWEEN 3 AND 2000),
    file_name text NOT NULL CHECK (length(file_name) BETWEEN 1 AND 255),
    format text NOT NULL CHECK (format IN ('JPEG', 'PNG', 'WEBP', 'GIF', 'TIFF')),
    width integer NOT NULL CHECK (width > 0),
    height integer NOT NULL CHECK (height > 0),
    facts jsonb NOT NULL,
    signals jsonb NOT NULL,
    average_hash text NOT NULL CHECK (average_hash ~ '^[0-9a-f]{16}$'),
    difference_hash text NOT NULL CHECK (difference_hash ~ '^[0-9a-f]{16}$'),
    perceptual_hash text NOT NULL CHECK (perceptual_hash ~ '^[0-9a-f]{16}$'),
    hit_id uuid REFERENCES hits (id) ON DELETE SET NULL,
    status text NOT NULL CHECK (status IN ('pending', 'relevant', 'irrelevant')),
    decided_by uuid REFERENCES users (id),
    decided_at timestamptz,
    decision_note text,
    added_by uuid NOT NULL REFERENCES users (id),
    added_at timestamptz NOT NULL,
    CHECK ((status = 'pending') = (decided_by IS NULL AND decided_at IS NULL)),
    CHECK ((provenance = 'found_online') = (source_url IS NOT NULL))
);
CREATE INDEX images_case ON images (case_id);
CREATE INDEX images_pending ON images (case_id) WHERE status = 'pending';

-- Fingerprints of images known to be forged or reused (templates sold online, stock
-- photos behind fake profiles), kept by the operator. No picture is stored, only hashes.
CREATE TABLE reference_images (
    id uuid PRIMARY KEY,
    label text NOT NULL CHECK (length(label) BETWEEN 3 AND 200),
    note text NOT NULL CHECK (length(note) <= 2000),
    sha256 text NOT NULL UNIQUE CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    average_hash text NOT NULL CHECK (average_hash ~ '^[0-9a-f]{16}$'),
    difference_hash text NOT NULL CHECK (difference_hash ~ '^[0-9a-f]{16}$'),
    perceptual_hash text NOT NULL CHECK (perceptual_hash ~ '^[0-9a-f]{16}$'),
    added_at timestamptz NOT NULL
);

ALTER TABLE findings ADD COLUMN image_id uuid REFERENCES images (id) ON DELETE SET NULL;
"""

DROP = r"""
ALTER TABLE findings DROP COLUMN image_id;
DROP TABLE images, reference_images;
DELETE FROM evidence WHERE kind IN ('image', 'image_preview');
ALTER TABLE evidence DROP CONSTRAINT evidence_kind_check,
    ADD CONSTRAINT evidence_kind_check CHECK (
        kind IN ('api_response', 'register_record', 'document', 'page_screenshot', 'page_html')
    );
"""


def upgrade() -> None:
    op.execute(SCHEMA)


def downgrade() -> None:
    op.execute(DROP)
