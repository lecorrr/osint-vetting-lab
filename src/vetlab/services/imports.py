"""Importing the bulk registers. Each import is one transaction: the new snapshot becomes
active, and the one it replaces goes, together or not at all. A failed import leaves the
previous snapshot in service and a note in the audit log."""

import hashlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from vetlab.db import registry
from vetlab.db.engine import SessionFactory
from vetlab.errors import DataFormatError, VetlabError
from vetlab.services import audit
from vetlab.sources import edr, opensanctions


@dataclass(frozen=True)
class ImportResult:
    source: str
    file_name: str
    sha256: str
    records: int
    skipped: int


def file_digest(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
            size += len(block)
    return digest.hexdigest(), size


def import_opensanctions(
    sessions: SessionFactory, path: Path, clock: Callable[[], datetime]
) -> ImportResult:
    def load(session: Session, snapshot: uuid.UUID) -> tuple[int, int]:
        stats = opensanctions.ParseStats()
        with path.open(encoding="utf-8", newline="") as stream:
            count = registry.load_opensanctions(
                session, snapshot, opensanctions.read_entities(stream, stats)
            )
        return count, stats.skipped_schema

    return _import(sessions, opensanctions.SOURCE, path, clock, load)


def import_edr(sessions: SessionFactory, path: Path, clock: Callable[[], datetime]) -> ImportResult:
    def load(session: Session, snapshot: uuid.UUID) -> tuple[int, int]:
        stats = edr.ParseStats()
        with edr.open_uo_xml(path) as stream:
            count = registry.load_edr(session, snapshot, edr.read_subjects(stream, stats))
        return count, stats.without_code

    return _import(sessions, edr.SOURCE, path, clock, load)


def _import(
    sessions: SessionFactory,
    source: str,
    path: Path,
    clock: Callable[[], datetime],
    load: Callable[[Session, uuid.UUID], tuple[int, int]],
) -> ImportResult:
    digest, size = file_digest(path)
    try:
        with sessions() as session, session.begin():
            snapshot = registry.begin_snapshot(
                session,
                source=source,
                file_name=path.name,
                sha256=digest,
                size_bytes=size,
                now=clock(),
            )
            records, skipped = load(session, snapshot)
            if records == 0:
                raise DataFormatError(f"{path.name} holds no records")
            registry.activate_snapshot(session, snapshot, records, clock())
            audit.append(
                session,
                actor_id=None,
                action="register.imported",
                case_id=None,
                details={
                    "source": source,
                    "sha256": digest,
                    "records": records,
                    "skipped": skipped,
                },
                now=clock(),
            )
    except VetlabError as error:
        with sessions() as session, session.begin():
            audit.append(
                session,
                actor_id=None,
                action="register.import_failed",
                case_id=None,
                details={"source": source, "sha256": digest, "error": type(error).__name__},
                now=clock(),
            )
        raise
    return ImportResult(source, path.name, digest, records, skipped)
