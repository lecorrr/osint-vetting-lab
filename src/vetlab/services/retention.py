"""Deleting cases whose retention date has passed, with everything they hold.

Personal data is kept for the purpose and no longer. The audit log keeps its entries,
which carry ids and counts only. Evidence files are deleted after the rows are committed,
and only when no remaining case cites the same file.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import delete, select

from vetlab.blobs import BlobStore
from vetlab.db.engine import SessionFactory
from vetlab.db.tables import Case, Evidence
from vetlab.services import audit


@dataclass(frozen=True)
class PurgeResult:
    cases: int
    files: int


def purge_expired(
    sessions: SessionFactory,
    blobs: BlobStore,
    today: date,
    clock: Callable[[], datetime],
    *,
    dry_run: bool = False,
) -> PurgeResult:
    with sessions() as session, session.begin():
        expired = list(session.scalars(select(Case.id).where(Case.retention_until < today)))
        if dry_run or not expired:
            return PurgeResult(len(expired), 0)
        digests = set(session.scalars(select(Evidence.sha256).where(Evidence.case_id.in_(expired))))
        session.execute(delete(Case).where(Case.id.in_(expired)))
        for case_id in expired:
            audit.append(
                session,
                actor_id=None,
                action="case.purged",
                case_id=case_id,
                details={"reason": "retention_expired"},
                now=clock(),
            )
        still_cited = set(
            session.scalars(select(Evidence.sha256).where(Evidence.sha256.in_(digests)))
        )
    orphaned = digests - still_cited
    for digest in orphaned:
        blobs.delete(digest)
    return PurgeResult(len(expired), len(orphaned))
