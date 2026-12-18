"""Imported registers: loading snapshots with COPY, and the searches screening runs on them.

Names are stored folded (see core.translit) and searched with trigram similarity, which
finds spellings that differ by transliteration or a letter or two. The matcher in core
then scores each candidate record properly; the database only narrows millions of rows
down to a few hundred.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, cast

import psycopg
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from vetlab.core.orgs import looks_like_org, org_key
from vetlab.core.records import EdrSubject as Subject
from vetlab.core.records import SanctionsEntity
from vetlab.core.translit import skeleton
from vetlab.db.tables import EdrCompany, EdrRole, OsEntity, OsName, SourceSnapshot

# Trigram similarity below which rows are not even considered.
SEARCH_THRESHOLD = 0.3


@dataclass(frozen=True)
class SnapshotInfo:
    id: uuid.UUID
    source: str
    file_name: str
    sha256: str
    records: int
    activated_at: datetime | None


@dataclass(frozen=True)
class SanctionsRow:
    entity_id: str
    schema: str
    kind: str
    name: str
    aliases: tuple[str, ...]
    birth_dates: tuple[str, ...]
    countries: tuple[str, ...]
    sanctions: tuple[str, ...]
    program_ids: tuple[str, ...]
    datasets: tuple[str, ...]
    last_change: str


@dataclass(frozen=True)
class EdrRoleRow:
    edrpou: str
    seq: int
    kind: str
    name: str
    raw: str
    citizenship: str | None
    code: str | None
    share_uah: Decimal | None
    share_percent: Decimal | None
    position: str | None


@dataclass(frozen=True)
class EdrCompanyRow:
    edrpou: str
    name: str
    short_name: str | None
    legal_form: str | None
    status: str | None
    registration: str | None
    registered_on: date | None
    capital_uah: Decimal | None
    beneficiary_absence: str | None
    roles: tuple[EdrRoleRow, ...]


def begin_snapshot(
    session: Session, *, source: str, file_name: str, sha256: str, size_bytes: int, now: datetime
) -> uuid.UUID:
    snapshot = SourceSnapshot(
        id=uuid.uuid4(),
        source=source,
        file_name=file_name,
        sha256=sha256,
        size_bytes=size_bytes,
        records=0,
        status="loading",
        started_at=now,
    )
    session.add(snapshot)
    session.flush()
    return snapshot.id


def activate_snapshot(
    session: Session, snapshot_id: uuid.UUID, records: int, now: datetime
) -> None:
    """Make the snapshot the one screening reads, and drop the rows of the one it replaces."""
    snapshot = session.get_one(SourceSnapshot, snapshot_id)
    old = session.scalars(
        select(SourceSnapshot.id).where(
            SourceSnapshot.source == snapshot.source, SourceSnapshot.status == "active"
        )
    ).all()
    if old:
        session.execute(
            update(SourceSnapshot).where(SourceSnapshot.id.in_(old)).values(status="superseded")
        )
        # Names and roles follow by cascade.
        session.execute(delete(OsEntity).where(OsEntity.snapshot_id.in_(old)))
        session.execute(delete(EdrCompany).where(EdrCompany.snapshot_id.in_(old)))
    snapshot.status = "active"
    snapshot.records = records
    snapshot.activated_at = now
    session.flush()


def mark_failed(session: Session, snapshot_id: uuid.UUID) -> None:
    session.execute(
        update(SourceSnapshot).where(SourceSnapshot.id == snapshot_id).values(status="failed")
    )


def active_snapshot(session: Session, source: str) -> SnapshotInfo | None:
    snapshot = session.scalars(
        select(SourceSnapshot).where(
            SourceSnapshot.source == source, SourceSnapshot.status == "active"
        )
    ).one_or_none()
    if snapshot is None:
        return None
    return SnapshotInfo(
        snapshot.id,
        snapshot.source,
        snapshot.file_name,
        snapshot.sha256,
        snapshot.records,
        snapshot.activated_at,
    )


def _driver(session: Session) -> psycopg.Connection[Any]:
    return cast(psycopg.Connection[Any], session.connection().connection.driver_connection)


def load_opensanctions(
    session: Session, snapshot_id: uuid.UUID, entities: Iterable[SanctionsEntity]
) -> int:
    count = 0
    driver = _driver(session)
    with driver.cursor() as cursor:
        with cursor.copy(
            "COPY os_entities (snapshot_id, entity_id, schema, kind, name, aliases, birth_dates,"
            " countries, identifiers, sanctions, program_ids, datasets, first_seen, last_seen,"
            " last_change) FROM STDIN"
        ) as entity_copy:
            names: list[tuple[object, ...]] = []
            for entity in entities:
                entity_copy.write_row(
                    (
                        snapshot_id,
                        entity.entity_id,
                        entity.schema,
                        entity.kind.value,
                        entity.name,
                        list(entity.aliases),
                        list(entity.birth_dates),
                        list(entity.countries),
                        list(entity.identifiers),
                        list(entity.sanctions),
                        list(entity.program_ids),
                        list(entity.datasets),
                        entity.first_seen,
                        entity.last_seen,
                        entity.last_change,
                    )
                )
                fold = skeleton if entity.is_person else org_key
                for name in dict.fromkeys((entity.name, *entity.aliases)):
                    folded = fold(name)
                    if folded:
                        names.append(
                            (snapshot_id, entity.entity_id, entity.is_person, name, folded)
                        )
                count += 1
        with cursor.copy(
            "COPY os_names (snapshot_id, entity_id, person, name, folded) FROM STDIN"
        ) as name_copy:
            for row in names:
                name_copy.write_row(row)
    return count


def load_edr(session: Session, snapshot_id: uuid.UUID, subjects: Iterable[Subject]) -> int:
    """Load every record, then keep one per code: the live one, else the first."""
    driver = _driver(session)
    with driver.cursor() as cursor:
        cursor.execute(
            "CREATE TEMP TABLE edr_load_companies (file_seq bigint, active boolean,"
            " LIKE edr_companies) ON COMMIT DROP"
        )
        cursor.execute(
            "CREATE TEMP TABLE edr_load_roles (file_seq bigint, LIKE edr_roles) ON COMMIT DROP"
        )
        _copy_edr(cursor, snapshot_id, subjects)
        cursor.execute(
            "CREATE TEMP TABLE edr_winners ON COMMIT DROP AS"
            " SELECT DISTINCT ON (edrpou) edrpou, file_seq FROM edr_load_companies"
            " ORDER BY edrpou, active DESC, file_seq"
        )
        cursor.execute(
            "INSERT INTO edr_companies SELECT c.snapshot_id, c.edrpou, c.name, c.short_name,"
            " c.legal_form, c.status, c.registration, c.registered_on, c.capital_uah,"
            " c.executive_power, c.beneficiary_absence, c.folded"
            " FROM edr_load_companies c JOIN edr_winners w USING (file_seq)"
        )
        inserted = cursor.rowcount
        cursor.execute(
            "INSERT INTO edr_roles SELECT r.snapshot_id, r.edrpou, r.seq, r.kind, r.name,"
            " r.folded, r.raw, r.citizenship, r.code, r.share_uah, r.share_percent, r.position"
            " FROM edr_load_roles r JOIN edr_winners w USING (file_seq)"
        )
    return inserted


def _copy_edr(
    cursor: psycopg.Cursor[Any], snapshot_id: uuid.UUID, subjects: Iterable[Subject]
) -> None:
    roles: list[tuple[object, ...]] = []
    with cursor.copy(
        "COPY edr_load_companies (file_seq, active, snapshot_id, edrpou, name, short_name,"
        " legal_form, status, registration, registered_on, capital_uah, executive_power,"
        " beneficiary_absence, folded) FROM STDIN"
    ) as company_copy:
        for file_seq, subject in enumerate(subjects):
            company_copy.write_row(
                (
                    file_seq,
                    subject.active,
                    snapshot_id,
                    subject.edrpou,
                    subject.name,
                    subject.short_name,
                    subject.legal_form,
                    subject.status,
                    subject.registration,
                    subject.registered_on,
                    subject.capital_uah,
                    subject.executive_power,
                    subject.beneficiary_absence,
                    org_key(subject.name),
                )
            )
            for seq, role in enumerate(subject.roles):
                folded = (
                    org_key(role.name)
                    if role.code or looks_like_org(role.name)
                    else (skeleton(role.name))
                )
                roles.append(
                    (
                        file_seq,
                        snapshot_id,
                        subject.edrpou,
                        seq,
                        role.kind.value,
                        role.name,
                        folded,
                        role.raw,
                        role.citizenship,
                        role.code,
                        role.share_uah,
                        role.share_percent,
                        role.position,
                    )
                )
    with cursor.copy(
        "COPY edr_load_roles (file_seq, snapshot_id, edrpou, seq, kind, name, folded, raw,"
        " citizenship, code, share_uah, share_percent, position) FROM STDIN"
    ) as role_copy:
        for row in roles:
            role_copy.write_row(row)


def _set_threshold(session: Session) -> None:
    session.execute(
        select(func.set_config("pg_trgm.similarity_threshold", str(SEARCH_THRESHOLD), True))
    )


def search_sanctions(
    session: Session,
    snapshot_id: uuid.UUID,
    folded: Sequence[str],
    *,
    person: bool,
    limit: int = 200,
) -> list[SanctionsRow]:
    """Entities with a name or alias close to any of the folded queries."""
    queries = [query for query in dict.fromkeys(folded) if query]
    if not queries:
        return []
    _set_threshold(session)
    ids: set[str] = set()
    for query in queries:
        ids.update(
            session.scalars(
                select(OsName.entity_id)
                .where(
                    OsName.snapshot_id == snapshot_id,
                    OsName.person.is_(person),
                    OsName.folded.op("%")(query),
                )
                .order_by(func.similarity(OsName.folded, query).desc())
                .limit(limit)
            ).all()
        )
    if not ids:
        return []
    rows = session.scalars(
        select(OsEntity).where(OsEntity.snapshot_id == snapshot_id, OsEntity.entity_id.in_(ids))
    ).all()
    return [
        SanctionsRow(
            row.entity_id,
            row.schema,
            row.kind,
            row.name,
            tuple(row.aliases),
            tuple(row.birth_dates),
            tuple(row.countries),
            tuple(row.sanctions),
            tuple(row.program_ids),
            tuple(row.datasets),
            row.last_change,
        )
        for row in sorted(rows, key=lambda row: row.entity_id)
    ]


def search_edr_roles(
    session: Session, snapshot_id: uuid.UUID, folded: Sequence[str], *, limit: int = 200
) -> list[EdrRoleRow]:
    """Founders, beneficiaries, signers and members with a name close to a folded query."""
    queries = [query for query in dict.fromkeys(folded) if query]
    if not queries:
        return []
    _set_threshold(session)
    found: dict[tuple[str, int], EdrRole] = {}
    for query in queries:
        for role in session.scalars(
            select(EdrRole)
            .where(EdrRole.snapshot_id == snapshot_id, EdrRole.folded.op("%")(query))
            .order_by(func.similarity(EdrRole.folded, query).desc())
            .limit(limit)
        ):
            found[(role.edrpou, role.seq)] = role
    return [_role_row(role) for key, role in sorted(found.items())]


def edr_company(session: Session, snapshot_id: uuid.UUID, edrpou: str) -> EdrCompanyRow | None:
    company = session.get(EdrCompany, (snapshot_id, edrpou))
    if company is None:
        return None
    roles = session.scalars(
        select(EdrRole)
        .where(EdrRole.snapshot_id == snapshot_id, EdrRole.edrpou == edrpou)
        .order_by(EdrRole.seq)
    ).all()
    return EdrCompanyRow(
        company.edrpou,
        company.name,
        company.short_name,
        company.legal_form,
        company.status,
        company.registration,
        company.registered_on,
        company.capital_uah,
        company.beneficiary_absence,
        tuple(_role_row(role) for role in roles),
    )


def search_edr_companies(
    session: Session, snapshot_id: uuid.UUID, name: str, *, limit: int = 20
) -> list[EdrCompanyRow]:
    folded = org_key(name)
    if not folded:
        return []
    _set_threshold(session)
    codes = session.scalars(
        select(EdrCompany.edrpou)
        .where(EdrCompany.snapshot_id == snapshot_id, EdrCompany.folded.op("%")(folded))
        .order_by(func.similarity(EdrCompany.folded, folded).desc())
        .limit(limit)
    ).all()
    return [row for code in codes if (row := edr_company(session, snapshot_id, code))]


def _role_row(role: EdrRole) -> EdrRoleRow:
    return EdrRoleRow(
        role.edrpou,
        role.seq,
        role.kind,
        role.name,
        role.raw,
        role.citizenship,
        role.code,
        role.share_uah,
        role.share_percent,
        role.position,
    )


def count_rows(session: Session, snapshot_id: uuid.UUID) -> dict[str, int]:
    """Row counts per register table, for import reports."""
    counts = {}
    for table in ("os_entities", "os_names", "edr_companies", "edr_roles"):
        counts[table] = (
            session.scalar(
                # The table names are constants from the tuple above, not input.
                text(f"SELECT count(*) FROM {table} WHERE snapshot_id = :id"),  # noqa: S608
                {"id": snapshot_id},
            )
            or 0
        )
    return counts
