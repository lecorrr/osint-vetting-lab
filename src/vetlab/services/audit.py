"""The audit log: an append-only hash chain of who did what and when.

Each entry's hash covers the previous entry's hash, so changing or removing an entry breaks
every hash after it, and `verify` says where. The database refuses UPDATE, DELETE and
TRUNCATE on the table (a trigger, plus revoked privileges for the application role); the
chain catches what someone with the owner's rights might still do. Entries are serialised
with a transaction-level advisory lock, so concurrent writers cannot fork the chain.
"""

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from vetlab.db.tables import AuditEntry

GENESIS = "0" * 64
_LOCK_KEY = 0x76657421  # any constant shared by every writer

type DetailValue = str | int | bool | list[str] | None


@dataclass(frozen=True)
class ChainReport:
    entries: int
    broken_at: int | None  # the id of the first entry whose hash does not hold


def append(
    session: Session,
    *,
    actor_id: uuid.UUID | None,
    action: str,
    case_id: uuid.UUID | None,
    details: Mapping[str, DetailValue],
    now: datetime,
) -> None:
    """Add an entry. Details carry ids and counts, never names or other personal data."""
    session.execute(select(func.pg_advisory_xact_lock(_LOCK_KEY)))
    previous = (
        session.scalars(select(AuditEntry.hash).order_by(AuditEntry.id.desc()).limit(1)).first()
        or GENESIS
    )
    at = now.astimezone(UTC)
    entry = AuditEntry(
        at=at,
        actor_id=actor_id,
        action=action,
        case_id=case_id,
        details=dict(details),
        prev_hash=previous,
        hash=_digest(previous, at, actor_id, action, case_id, details),
    )
    session.add(entry)
    session.flush()


def verify(session: Session) -> ChainReport:
    previous = GENESIS
    count = 0
    # Streamed in batches; closed explicitly because a broken chain stops the reading early.
    entries = session.scalars(
        select(AuditEntry).order_by(AuditEntry.id).execution_options(yield_per=1000)
    )
    try:
        for entry in entries:
            count += 1
            expected = _digest(
                previous,
                entry.at.astimezone(UTC),
                entry.actor_id,
                entry.action,
                entry.case_id,
                entry.details,
            )
            if entry.prev_hash != previous or entry.hash != expected:
                return ChainReport(count, entry.id)
            previous = entry.hash
    finally:
        entries.close()
    return ChainReport(count, None)


def _digest(
    previous: str,
    at: datetime,
    actor_id: uuid.UUID | None,
    action: str,
    case_id: uuid.UUID | None,
    details: Mapping[str, object],
) -> str:
    payload = json.dumps(
        [
            previous,
            at.isoformat(),
            str(actor_id) if actor_id else None,
            action,
            str(case_id) if case_id else None,
            details,
        ],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode()).hexdigest()
