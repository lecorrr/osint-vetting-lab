"""What a report says, without the language it is said in. The services fill it in; the
renderer turns it into Ukrainian or English HTML and PDF."""

from dataclasses import dataclass, field
from datetime import date, datetime

from vetlab.core.risk import Label


@dataclass(frozen=True)
class Reason:
    code: str
    values: dict[str, str]


@dataclass(frozen=True)
class SourceStatus:
    label: Label
    status: str  # ok, skipped, failed
    reason: str | None
    reliability: str
    results: int | None
    snapshot: str | None  # the imported file's SHA-256, for bulk sources


@dataclass(frozen=True)
class MatchItem:
    source: Label
    target: str  # person, organisation
    band: str
    score: str
    title: str
    facts: list[tuple[str, str]]  # (fact code, value)
    reasons: list[Reason]
    link: list[tuple[str, str]]  # (relation, organisation or name), candidate first
    status: str  # confirmed, rejected, pending
    decided_by: str | None
    decided_at: datetime | None
    note: str | None
    evidence: str  # "E3"


@dataclass(frozen=True)
class CheckItem:
    outcome: str
    code: str
    severity: str | None
    values: dict[str, str]
    evidence: str | None


@dataclass(frozen=True)
class ClaimItem:
    organisation: str
    country: str
    registration_number: str | None
    role: str
    position_title: str | None
    start: date
    end: date | None
    checks: list[CheckItem]
    website: str | None = None


@dataclass(frozen=True)
class FindingItem:
    number: int
    category: Label
    title: Label
    statement: Label
    reliability: str
    credibility: int
    likelihood: int
    impact: int
    level_id: str
    level: Label
    evidence: list[str]


@dataclass(frozen=True)
class EvidenceItem:
    ref: str
    description: str
    kind: str
    source: str
    locator: str
    retrieved_at: datetime
    sha256: str


@dataclass(frozen=True)
class MonitorLine:
    """One monitoring source over all runs of the case."""

    label: Label
    reliability: str
    runs: int
    runs_ok: int
    runs_failed: int
    skip_reason: str | None  # set when the source was never read
    items: int
    hits: int


@dataclass(frozen=True)
class HitItem:
    source: Label
    title: str
    url: str | None
    published_at: datetime | None
    snippet: str
    target: str  # person, organisation
    band: str
    score: str
    reasons: list[Reason]
    status: str  # relevant, irrelevant, pending
    decided_by: str | None
    decided_at: datetime | None
    note: str | None
    evidence: str
    captures: list[str]  # evidence refs of pages saved from this hit


@dataclass(frozen=True)
class Monitoring:
    interval_hours: int
    ends_on: date
    active: bool
    stopped_reason: str | None
    runs: int
    covered_from: datetime | None
    covered_to: datetime | None
    lines: list[MonitorLine]
    relevant: list[HitItem]
    dismissed: list[HitItem]
    pending: list[HitItem]


@dataclass(frozen=True)
class CaptureItem:
    title: str
    url: str
    final_url: str
    captured_at: datetime
    http_status: int | None
    complete: bool
    truncated: bool
    refused_requests: int
    screenshot: str  # evidence refs
    html: str
    preview: str  # base64 PNG of the top of the page, for the report only
    archive_state: str
    archive_url: str | None
    archived_at: datetime | None
    archive_note: str | None
    requested_by: str


@dataclass(frozen=True)
class ImageSignalItem:
    code: str
    values: dict[str, str]
    warning: bool


@dataclass(frozen=True)
class ImageItem:
    file_name: str
    provenance: str  # submitted, found_online, other
    depicts: str
    note: str
    source_url: str | None
    hit_title: str | None
    format: str
    width: int
    height: int
    size_bytes: int
    facts: list[tuple[str, str | Label]]  # (fact code, value)
    map_url: str | None
    signals: list[ImageSignalItem]
    search_links: list[tuple[str, str]]  # (engine, url)
    search_withheld: str | None  # person, not_public
    status: str  # relevant, irrelevant, pending
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None
    added_by: str
    added_at: datetime
    evidence: str
    thumbnail_evidence: str | None
    preview: str  # base64 PNG made by the inspector
    thumbnail: str | None  # base64 PNG of the embedded thumbnail, shown when it differs


@dataclass(frozen=True)
class DiagramNode:
    key: str
    kind: str  # person, organisation, court_case
    label: str
    candidate: bool
    risks: list[str]  # sanctioned, pep, hostile_state, litigation
    x: float  # in [-1, 1], the candidate in the middle
    y: float


@dataclass(frozen=True)
class DiagramEdge:
    source: str  # node keys
    target: str
    firm: bool  # a register or court record the analyst confirmed
    relations: list[str]
    share_percent: float | None


@dataclass(frozen=True)
class PathStep:
    relations: list[str]
    forward: bool  # the link runs towards the node this step reaches
    firm: bool
    evidence: list[str]  # E3, E5
    label: str  # the node this step reaches
    risks: list[str]


@dataclass(frozen=True)
class RiskPath:
    steps: list[PathStep]
    firm: bool

    @property
    def evidence(self) -> list[str]:
        """Every step's evidence once, in the order of the evidence list."""
        refs = {ref for step in self.steps for ref in step.evidence}
        return sorted(refs, key=lambda ref: int(ref.removeprefix("E")))


@dataclass(frozen=True)
class Connections:
    candidate: str
    nodes: list[DiagramNode]
    edges: list[DiagramEdge]
    paths: list[RiskPath]


@dataclass(frozen=True)
class WebsiteItem:
    domain: str
    origin: str  # declared, found
    note: str | None
    organisations: list[str]  # stated employers whose website it is
    registry: str  # found, not_registered, no_service, not_consulted
    registered_on: str | None
    registrar: str | None
    certificates: int | None  # None: the logs were not consulted
    certificates_first: str | None
    certificates_last: str | None
    issuers: list[str]
    archive_months: int | None  # None: the archive was not consulted
    archive_first: str | None
    archive_last: str | None
    links: list[tuple[str, str]]  # (first, last or calendar; address)
    evidence: list[str]


@dataclass(frozen=True)
class UsernameLine:
    username: str
    origin: str  # declared, found
    results: list[tuple[Label, str, str | None]]  # (platform, result, evidence ref)


@dataclass(frozen=True)
class SearchItem:
    run_at: datetime
    run_by: str
    kind: str  # search, profile
    target: str  # the engine's or platform's name
    query: str
    planned: bool
    outcome: str  # nothing_relevant, relevant
    note: str | None


@dataclass(frozen=True)
class Searches:
    entries: list[SearchItem]
    planned_queries: int
    unlogged_queries: int
    planned_profiles: int
    unlogged_profiles: int


@dataclass(frozen=True)
class LevelInfo:
    id: str
    label: Label
    handling: Label


@dataclass(frozen=True)
class ReportData:
    reference: str
    generated_at: datetime
    approved: bool
    position: str
    purpose: str
    legal_basis: str
    analyst: str
    approver: str | None
    approved_at: datetime | None
    retention_until: date
    subject_name: str
    subject_latin: str | None
    birth_date: date
    citizenships: list[str]
    declared_no_interests: bool
    consent_given_on: date | None
    consent_scopes: list[Label]
    consent_document: str | None
    screened_at: datetime | None
    sources: list[SourceStatus]
    overall: LevelInfo | None
    levels: list[LevelInfo]
    matrix: list[list[tuple[int, str]]]  # [likelihood 5..1][impact 1..5] -> (count, level id)
    findings: list[FindingItem]
    claims: list[ClaimItem]
    other_checks: list[CheckItem]  # not tied to a claim: undisclosed roles, hostile links
    matches: list[MatchItem]
    evidence: list[EvidenceItem]
    categories: list[Label] = field(default_factory=list)
    monitoring: Monitoring | None = None
    captures: list[CaptureItem] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)  # declared by the candidate
    profiles: list[str] = field(default_factory=list)
    images: list[ImageItem] = field(default_factory=list)
    connections: Connections | None = None
    usernames: list[str] = field(default_factory=list)  # declared by the candidate
    websites: list[WebsiteItem] = field(default_factory=list)
    accounts: list[UsernameLine] = field(default_factory=list)
    searches: Searches | None = None
