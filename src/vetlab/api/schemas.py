"""Request and response bodies. Requests forbid unknown fields, so a client cannot set
anything the API does not offer (an owner, a status, an approval)."""

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from vetlab.core.model import ClaimRole

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Country = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]
EmailText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=254)]
UrlText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=2048)]
MonitorSource = Literal["gdelt", "feeds", "telegram"]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SubjectIn(_Request):
    surname: ShortText
    given_name: ShortText
    patronymic: ShortText | None = None
    surname_latin: ShortText | None = None
    given_name_latin: ShortText | None = None
    birth_date: date
    citizenships: list[Country] = Field(min_length=1, max_length=5)
    declared_no_interests: bool = False
    emails: tuple[EmailText, ...] = Field(default=(), max_length=10)
    profiles: tuple[UrlText, ...] = Field(default=(), max_length=10)


class ClaimIn(_Request):
    organisation: ShortText
    country: Country
    registration_number: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)] | None
    ) = None
    role: ClaimRole
    position_title: ShortText | None = None
    start: date
    end: date | None = None


class CaseIn(_Request):
    position: ShortText
    purpose: LongText
    legal_basis: ShortText
    retention_until: date | None = None
    subject: SubjectIn
    claims: list[ClaimIn] = Field(default_factory=list, max_length=50)


class DecisionIn(_Request):
    confirm: bool
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=2000)]


class FindingIn(_Request):
    category: ShortText
    title_uk: ShortText
    title_en: ShortText
    statement_uk: LongText
    statement_en: LongText
    grade: Annotated[str, StringConstraints(pattern=r"^[A-Fa-f][1-6]$")]
    likelihood: int = Field(ge=1, le=5)
    impact: int = Field(ge=1, le=5)
    evidence_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)


class ActorOut(BaseModel):
    id: uuid.UUID
    username: str
    role: str


class CaseSummaryOut(BaseModel):
    id: uuid.UUID
    reference: str
    position: str
    status: str
    created_at: datetime
    retention_until: date


class ClaimOut(BaseModel):
    id: uuid.UUID
    organisation: str
    country: str
    registration_number: str | None
    role: str
    position_title: str | None
    start: date
    end: date | None


class ConsentOut(BaseModel):
    given_on: date
    scopes: list[str]
    document_id: uuid.UUID | None
    withdrawn_at: datetime | None


class CaseOut(CaseSummaryOut):
    purpose: str
    legal_basis: str
    owner_id: uuid.UUID
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    subject: dict[str, Any]
    claims: list[ClaimOut]
    consent: ConsentOut | None
    latest_screening_id: uuid.UUID | None


class ScreeningOut(BaseModel):
    id: uuid.UUID
    started_at: datetime
    finished_at: datetime
    sources: dict[str, Any]
    matches: int
    checks: int


class MatchOut(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    source: str
    target: str
    record: dict[str, Any]
    link: list[dict[str, Any]]
    score: float
    band: str
    reasons: list[dict[str, Any]]
    evidence_id: uuid.UUID
    status: str
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_note: str | None


class CheckOut(BaseModel):
    id: uuid.UUID
    claim_id: uuid.UUID | None
    match_id: uuid.UUID | None
    outcome: str
    code: str
    severity: str | None
    details: dict[str, Any]
    evidence_id: uuid.UUID | None


class FindingOut(BaseModel):
    id: uuid.UUID
    category: str
    title_uk: str
    title_en: str
    statement_uk: str
    statement_en: str
    grade: str
    likelihood: int
    impact: int
    level: str
    evidence_ids: list[uuid.UUID]
    match_id: uuid.UUID | None
    check_id: uuid.UUID | None
    hit_id: uuid.UUID | None


class DraftedOut(BaseModel):
    created: int


class AuditOut(BaseModel):
    entries: int
    intact: bool
    broken_at: int | None


ReportLanguage = Literal["uk", "en"]
ReportFormat = Literal["pdf", "html"]


class WatchIn(_Request):
    sources: list[MonitorSource] = Field(min_length=1, max_length=3)
    interval_hours: int = Field(ge=1, le=720)
    ends_on: date


class WatchOut(BaseModel):
    sources: list[str]
    interval_hours: int
    ends_on: date
    active: bool
    next_run_at: datetime
    last_run_at: datetime | None
    stopped_reason: str | None


class RunOut(BaseModel):
    run_id: uuid.UUID | None
    new_hits: int
    to_review: int
    sources: dict[str, dict[str, str | int]]
    stopped: str | None


class HitOut(BaseModel):
    id: uuid.UUID
    source: str
    item_ref: str
    url: str | None
    title: str
    published_at: datetime | None
    snippet: str
    target: str
    matched: str
    score: float
    band: str
    reasons: list[dict[str, Any]]
    evidence_id: uuid.UUID
    status: str
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_note: str | None


class AlertOut(HitOut):
    case_id: uuid.UUID
    case_reference: str


class HitDecisionIn(_Request):
    relevant: bool
    reason: LongText


class CaptureIn(_Request):
    url: UrlText
    hit_id: uuid.UUID | None = None
    archive: bool = False  # ask the Wayback Machine for a new public copy


class CaptureOut(BaseModel):
    id: uuid.UUID
    url: str
    final_url: str
    title: str
    http_status: int | None
    complete: bool
    truncated: bool
    refused_requests: int
    screenshot_id: uuid.UUID
    html_id: uuid.UUID
    hit_id: uuid.UUID | None
    archive_state: str
    archive_url: str | None
    archived_at: datetime | None
    archive_note: str | None
    captured_at: datetime


ImageProvenance = Literal["submitted", "found_online", "other"]
ImageDepicts = Literal["document", "place", "object", "person", "other"]


class ImageForm(BaseModel):
    """The form fields sent with an uploaded image. Not `extra="forbid"`: the file itself
    arrives as another field of the same form."""

    provenance: ImageProvenance
    depicts: ImageDepicts
    note: LongText
    source_url: UrlText | None = None
    hit_id: uuid.UUID | None = None


class ImageDownloadIn(_Request):
    url: UrlText
    depicts: ImageDepicts
    note: LongText
    hit_id: uuid.UUID | None = None


class ImageDecisionIn(_Request):
    relevant: bool
    reason: LongText


class SearchLinkOut(BaseModel):
    engine: str
    url: str


class ImageOut(BaseModel):
    id: uuid.UUID
    provenance: str
    depicts: str
    source_url: str | None
    note: str
    file_name: str
    format: str
    width: int
    height: int
    facts: dict[str, Any]
    signals: list[dict[str, Any]]
    average_hash: str
    difference_hash: str
    perceptual_hash: str
    evidence_id: uuid.UUID
    preview_id: uuid.UUID
    thumbnail_id: uuid.UUID | None
    hit_id: uuid.UUID | None
    reverse_search: list[SearchLinkOut]
    reverse_search_withheld: str | None  # person, not_public
    status: str
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_note: str | None
    added_at: datetime


GraphFormat = Literal["gexf", "graphml", "maltego"]
NodeKey = Annotated[str, StringConstraints(min_length=1, max_length=300)]


class LinkOut(BaseModel):
    relation: str
    basis: str  # register, claim, court
    status: str  # confirmed, unconfirmed, unverified, contradicted
    firm: bool
    share_percent: float | None
    start: str | None
    end: str | None
    evidence: list[uuid.UUID]


class NodeOut(BaseModel):
    key: str
    kind: str  # person, organisation, court_case
    label: str
    identifier: str | None
    country: str | None
    flags: list[str]
    details: dict[str, str]
    mentions: int
    evidence: list[uuid.UUID]  # behind its flags: a listing, a court record
    distance: int | None  # hops from the candidate; None when nothing connects them
    x: float  # a radial layout in [-1, 1], the candidate in the middle
    y: float


class EdgeOut(BaseModel):
    source: str
    target: str
    firm: bool
    links: list[LinkOut]


class StepOut(BaseModel):
    start: str
    end: str
    forward: bool  # the edge runs from start to end, not the other way
    firm: bool
    relations: list[str]


class PathOut(BaseModel):
    keys: list[str]
    firm: bool
    weak_steps: int
    steps: list[StepOut]


class GraphOut(BaseModel):
    reference: str
    screened_at: datetime | None
    nodes: list[NodeOut]
    edges: list[EdgeOut]
    risk_paths: list[PathOut]
