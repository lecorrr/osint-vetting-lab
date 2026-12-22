"""ORM mapping of the schema in migrations/versions. The SQL there is the source of truth;
tests/integration/test_schema.py fails when the two drift apart."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

TIMESTAMP = DateTime(timezone=True)


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        uuid.UUID: UUID(as_uuid=True),
        datetime: TIMESTAMP,
        date: Date,
        str: Text,
        dict[str, Any]: JSONB,
        list[str]: ARRAY(Text),
    }


def _trigram(name: str, column: str) -> Index:
    return Index(name, column, postgresql_using="gin", postgresql_ops={column: "gin_trgm_ops"})


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(unique=True)
    role: Mapped[str]
    key_hash: Mapped[str] = mapped_column(unique=True)
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime]


class SourceSnapshot(Base):
    __tablename__ = "source_snapshots"
    __table_args__ = (
        Index(
            "one_active_snapshot_per_source",
            "source",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    source: Mapped[str]
    file_name: Mapped[str]
    sha256: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    records: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    status: Mapped[str]
    started_at: Mapped[datetime]
    activated_at: Mapped[datetime | None]


class OsEntity(Base):
    __tablename__ = "os_entities"
    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_snapshots.id", ondelete="CASCADE"), primary_key=True
    )
    entity_id: Mapped[str] = mapped_column(primary_key=True)
    schema: Mapped[str]
    kind: Mapped[str]
    name: Mapped[str]
    aliases: Mapped[list[str]]
    birth_dates: Mapped[list[str]]
    countries: Mapped[list[str]]
    identifiers: Mapped[list[str]]
    sanctions: Mapped[list[str]]
    program_ids: Mapped[list[str]]
    datasets: Mapped[list[str]]
    first_seen: Mapped[str]
    last_seen: Mapped[str]
    last_change: Mapped[str]


class OsName(Base):
    __tablename__ = "os_names"
    __table_args__ = (
        ForeignKeyConstraint(
            ["snapshot_id", "entity_id"],
            ["os_entities.snapshot_id", "os_entities.entity_id"],
            ondelete="CASCADE",
        ),
        _trigram("os_names_folded", "folded"),
        Index("os_names_entity", "snapshot_id", "entity_id"),
        # The table has no key of its own; the ORM needs one to map it.
        {"info": {"no_primary_key": True}},
    )
    snapshot_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    entity_id: Mapped[str] = mapped_column(primary_key=True)
    person: Mapped[bool]
    name: Mapped[str] = mapped_column(primary_key=True)
    folded: Mapped[str]


class EdrCompany(Base):
    __tablename__ = "edr_companies"
    __table_args__ = (_trigram("edr_companies_folded", "folded"),)
    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_snapshots.id", ondelete="CASCADE"), primary_key=True
    )
    edrpou: Mapped[str] = mapped_column(CHAR(8), primary_key=True)
    name: Mapped[str]
    short_name: Mapped[str | None]
    legal_form: Mapped[str | None]
    status: Mapped[str | None]
    registration: Mapped[str | None]
    registered_on: Mapped[date | None]
    capital_uah: Mapped[Decimal | None] = mapped_column(Numeric)
    executive_power: Mapped[str | None]
    beneficiary_absence: Mapped[str | None]
    folded: Mapped[str]


class EdrRole(Base):
    __tablename__ = "edr_roles"
    __table_args__ = (
        ForeignKeyConstraint(
            ["snapshot_id", "edrpou"],
            ["edr_companies.snapshot_id", "edr_companies.edrpou"],
            ondelete="CASCADE",
        ),
        _trigram("edr_roles_folded", "folded"),
        Index("edr_roles_code", "snapshot_id", "code", postgresql_where=text("code IS NOT NULL")),
    )
    snapshot_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    edrpou: Mapped[str] = mapped_column(CHAR(8), primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str]
    name: Mapped[str]
    folded: Mapped[str]
    raw: Mapped[str]
    citizenship: Mapped[str | None]
    code: Mapped[str | None] = mapped_column(CHAR(8))
    share_uah: Mapped[Decimal | None] = mapped_column(Numeric)
    share_percent: Mapped[Decimal | None] = mapped_column(Numeric)
    position: Mapped[str | None]


class Case(Base):
    __tablename__ = "cases"
    __table_args__ = (Index("cases_owner", "owner_id"), Index("cases_retention", "retention_until"))
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(unique=True)
    position: Mapped[str]
    purpose: Mapped[str]
    legal_basis: Mapped[str]
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str]
    retention_until: Mapped[date]
    created_at: Mapped[datetime]
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None]


class Subject(Base):
    __tablename__ = "subjects"
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True
    )
    surname: Mapped[str]
    given_name: Mapped[str]
    patronymic: Mapped[str | None]
    surname_latin: Mapped[str | None]
    given_name_latin: Mapped[str | None]
    birth_date: Mapped[date]
    citizenships: Mapped[list[str]]
    declared_no_interests: Mapped[bool]
    emails: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))
    profiles: Mapped[list[str]] = mapped_column(server_default=text("'{}'"))


class Claim(Base):
    __tablename__ = "claims"
    __table_args__ = (Index("claims_case", "case_id"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    organisation: Mapped[str]
    country: Mapped[str] = mapped_column(CHAR(2))
    registration_number: Mapped[str | None]
    role: Mapped[str]
    position_title: Mapped[str | None]
    start_date: Mapped[date]
    end_date: Mapped[date | None]
    website: Mapped[str | None]


class Screening(Base):
    __tablename__ = "screenings"
    __table_args__ = (Index("screenings_case", "case_id", "started_at"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    run_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime]
    sources: Mapped[dict[str, Any]]


class Evidence(Base):
    __tablename__ = "evidence"
    __table_args__ = (Index("evidence_case", "case_id"), Index("evidence_sha256", "sha256"))
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    sha256: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    media_type: Mapped[str]
    kind: Mapped[str]
    source: Mapped[str]
    locator: Mapped[str]
    retrieved_at: Mapped[datetime]
    screening_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("screenings.id", ondelete="SET NULL")
    )
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("source_snapshots.id", ondelete="SET NULL")
    )
    description: Mapped[str]


class Consent(Base):
    __tablename__ = "consents"
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True
    )
    given_on: Mapped[date]
    scopes: Mapped[list[str]]
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("evidence.id", ondelete="SET NULL")
    )
    recorded_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    recorded_at: Mapped[datetime]
    withdrawn_at: Mapped[datetime | None]


class Match(Base):
    __tablename__ = "matches"
    __table_args__ = (Index("matches_screening", "screening_id"), Index("matches_case", "case_id"))
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    screening_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("screenings.id", ondelete="CASCADE"))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("matches.id", ondelete="CASCADE")
    )
    source: Mapped[str]
    target: Mapped[str]
    record_ref: Mapped[str]
    record: Mapped[dict[str, Any]]
    link: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    score: Mapped[Decimal] = mapped_column(Numeric(4, 3))
    band: Mapped[str]
    reasons: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    evidence_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evidence.id"))
    status: Mapped[str]
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None]
    decision_note: Mapped[str | None]


class Check(Base):
    __tablename__ = "checks"
    __table_args__ = (Index("checks_screening", "screening_id"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    screening_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("screenings.id", ondelete="CASCADE"))
    claim_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("claims.id", ondelete="SET NULL"))
    match_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"))
    outcome: Mapped[str]
    code: Mapped[str]
    severity: Mapped[str | None]
    details: Mapped[dict[str, Any]]
    evidence_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("evidence.id"))


class Finding(Base):
    __tablename__ = "findings"
    __table_args__ = (Index("findings_case", "case_id"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    category: Mapped[str]
    title_uk: Mapped[str]
    title_en: Mapped[str]
    statement_uk: Mapped[str]
    statement_en: Mapped[str]
    reliability: Mapped[str] = mapped_column(CHAR(1))
    credibility: Mapped[int] = mapped_column(SmallInteger)
    likelihood: Mapped[int] = mapped_column(SmallInteger)
    impact: Mapped[int] = mapped_column(SmallInteger)
    match_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("matches.id", ondelete="SET NULL")
    )
    check_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("checks.id", ondelete="SET NULL"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]
    hit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("hits.id", ondelete="SET NULL"))
    image_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("images.id", ondelete="SET NULL"))


class FindingEvidence(Base):
    __tablename__ = "finding_evidence"
    finding_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("findings.id", ondelete="CASCADE"), primary_key=True
    )
    evidence_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence.id", ondelete="CASCADE"), primary_key=True
    )


class AuditEntry(Base):
    __tablename__ = "audit_log"
    __table_args__ = (Index("audit_log_case", "case_id"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime]
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str]
    case_id: Mapped[uuid.UUID | None]
    details: Mapped[dict[str, Any]]
    prev_hash: Mapped[str]
    hash: Mapped[str] = mapped_column(unique=True)


class Watch(Base):
    __tablename__ = "watches"
    __table_args__ = (Index("watches_due", "next_run_at", postgresql_where=text("active")),)
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True
    )
    sources: Mapped[list[str]]
    interval_hours: Mapped[int] = mapped_column(Integer)
    ends_on: Mapped[date]
    active: Mapped[bool]
    next_run_at: Mapped[datetime]
    last_run_at: Mapped[datetime | None]
    stopped_reason: Mapped[str | None]
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]


class MonitorRun(Base):
    __tablename__ = "monitor_runs"
    __table_args__ = (Index("monitor_runs_case", "case_id", "started_at"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    run_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime]
    period_from: Mapped[datetime]
    period_to: Mapped[datetime]
    sources: Mapped[dict[str, Any]]


class Hit(Base):
    __tablename__ = "hits"
    __table_args__ = (
        UniqueConstraint("case_id", "source", "item_ref"),
        Index("hits_pending", "case_id", postgresql_where=text("status = 'pending'")),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("monitor_runs.id", ondelete="CASCADE"))
    source: Mapped[str]
    item_ref: Mapped[str]
    url: Mapped[str | None]
    title: Mapped[str]
    published_at: Mapped[datetime | None]
    snippet: Mapped[str]
    target: Mapped[str]
    matched: Mapped[str]
    score: Mapped[Decimal] = mapped_column(Numeric(4, 3))
    band: Mapped[str]
    reasons: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    evidence_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evidence.id"))
    status: Mapped[str]
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None]
    decision_note: Mapped[str | None]


class Capture(Base):
    __tablename__ = "captures"
    __table_args__ = (
        Index("captures_case", "case_id"),
        Index(
            "captures_archive_pending",
            "captured_at",
            postgresql_where=text("archive_state = 'pending'"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    url: Mapped[str]
    final_url: Mapped[str]
    title: Mapped[str]
    http_status: Mapped[int | None] = mapped_column(Integer)
    complete: Mapped[bool]
    truncated: Mapped[bool]
    refused_requests: Mapped[int] = mapped_column(Integer)
    screenshot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evidence.id"))
    html_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evidence.id"))
    hit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("hits.id", ondelete="SET NULL"))
    archive_state: Mapped[str]
    archive_job: Mapped[str | None]
    archive_url: Mapped[str | None]
    archived_at: Mapped[datetime | None]
    archive_note: Mapped[str | None]
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    captured_at: Mapped[datetime]


class Image(Base):
    __tablename__ = "images"
    __table_args__ = (
        Index("images_case", "case_id"),
        Index("images_pending", "case_id", postgresql_where=text("status = 'pending'")),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    evidence_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evidence.id"))
    preview_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evidence.id"))
    thumbnail_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("evidence.id"))
    provenance: Mapped[str]
    depicts: Mapped[str]
    source_url: Mapped[str | None]
    note: Mapped[str]
    file_name: Mapped[str]
    format: Mapped[str]
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    facts: Mapped[dict[str, Any]]
    signals: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    average_hash: Mapped[str]
    difference_hash: Mapped[str]
    perceptual_hash: Mapped[str]
    hit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("hits.id", ondelete="SET NULL"))
    status: Mapped[str]
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None]
    decision_note: Mapped[str | None]
    added_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    added_at: Mapped[datetime]


class ReferenceImage(Base):
    __tablename__ = "reference_images"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    label: Mapped[str]
    note: Mapped[str]
    sha256: Mapped[str] = mapped_column(unique=True)
    average_hash: Mapped[str]
    difference_hash: Mapped[str]
    perceptual_hash: Mapped[str]
    added_at: Mapped[datetime]


class Identifier(Base):
    """A username or website the vetting looks at, declared or found."""

    __tablename__ = "identifiers"
    __table_args__ = (
        UniqueConstraint("case_id", "kind", "value"),
        Index("identifiers_case", "case_id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    kind: Mapped[str]
    value: Mapped[str]
    origin: Mapped[str]
    note: Mapped[str | None]
    added_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    added_at: Mapped[datetime]


class WebsiteRecord(Base):
    """What records said about a website at one screening; a null column was not read."""

    __tablename__ = "website_records"
    __table_args__ = (
        UniqueConstraint("screening_id", "identifier_id"),
        Index("website_records_screening", "screening_id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    screening_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("screenings.id", ondelete="CASCADE"))
    identifier_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("identifiers.id", ondelete="CASCADE")
    )
    domain: Mapped[str]
    registration: Mapped[dict[str, Any] | None]
    registration_evidence_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("evidence.id"))
    certificates: Mapped[dict[str, Any] | None]
    certificates_evidence_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("evidence.id"))
    archive: Mapped[dict[str, Any] | None]
    archive_evidence_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("evidence.id"))


class SearchLogEntry(Base):
    """A search the analyst ran by hand, and what came of it."""

    __tablename__ = "search_log"
    __table_args__ = (Index("search_log_case", "case_id", "run_at"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    kind: Mapped[str]
    target: Mapped[str]
    query: Mapped[str]
    plan_key: Mapped[str | None]
    outcome: Mapped[str]
    note: Mapped[str | None]
    run_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    run_at: Mapped[datetime]
