"""The reference library: fingerprints of images known to be forged or reused, such as a
document template sold online or a stock photo behind fake profiles.

The operator keeps it from the command line. Only the hashes are stored, never the
picture, so the library can hold what came from another case without keeping that case's
data. Every image added to a case is compared with it at that moment.
"""

import uuid
from datetime import datetime
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.orm import Session

from vetlab.core.imagehash import to_hex
from vetlab.core.images import Inspector, sniff_format
from vetlab.db.tables import ReferenceImage
from vetlab.errors import ConflictError, InvalidInputError, NotFoundError
from vetlab.services import audit


def add_reference(
    session: Session,
    data: bytes,
    *,
    label: str,
    note: str,
    inspector: Inspector,
    now: datetime,
) -> ReferenceImage:
    label, note = label.strip(), note.strip()
    if not 3 <= len(label) <= 200:
        raise InvalidInputError("a label is 3 to 200 characters")
    if len(note) > 2000:
        raise InvalidInputError("a note is at most 2000 characters")
    digest = sha256(data).hexdigest()
    existing = session.scalar(select(ReferenceImage).where(ReferenceImage.sha256 == digest))
    if existing is not None:
        raise ConflictError(f"this file is already in the library as {existing.label!r}")
    sniff_format(data)
    fingerprint = inspector.inspect(data).fingerprint
    reference = ReferenceImage(
        id=uuid.uuid4(),
        label=label,
        note=note,
        sha256=digest,
        average_hash=to_hex(fingerprint.average),
        difference_hash=to_hex(fingerprint.difference),
        perceptual_hash=to_hex(fingerprint.perceptual),
        added_at=now,
    )
    session.add(reference)
    session.flush()
    audit.append(
        session,
        actor_id=None,
        action="reference.added",
        case_id=None,
        details={"reference_id": str(reference.id), "label": label},
        now=now,
    )
    return reference


def list_references(session: Session) -> list[ReferenceImage]:
    return list(session.scalars(select(ReferenceImage).order_by(ReferenceImage.added_at)))


def remove_reference(session: Session, reference_id: uuid.UUID, now: datetime) -> None:
    reference = session.get(ReferenceImage, reference_id)
    if reference is None:
        raise NotFoundError("no such reference image")
    session.delete(reference)
    audit.append(
        session,
        actor_id=None,
        action="reference.removed",
        case_id=None,
        details={"reference_id": str(reference_id), "label": reference.label},
        now=now,
    )
