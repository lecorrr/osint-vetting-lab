"""Cases: one candidate, one purpose, one consent, one retention date.

Access: an analyst sees their own cases; a supervisor sees every case. A case someone may
not see answers "not found", so ids cannot be probed. Approval is a second person's act:
a supervisor approves, and never a case of their own. An approved case is read-only.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from vetlab.blobs import BlobStore
from vetlab.core.accounts import normalize_username, platform_of
from vetlab.core.model import ClaimRole
from vetlab.core.risk import Policy
from vetlab.core.websites import normalize_domain
from vetlab.db.tables import (
    Case,
    Claim,
    Consent,
    Evidence,
    Hit,
    Identifier,
    Image,
    Match,
    Screening,
    Subject,
    Watch,
)
from vetlab.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from vetlab.services import audit
from vetlab.services.users import Actor
from vetlab.sources.hibp import check_email

DEFAULT_RETENTION = timedelta(days=365)
MAX_RETENTION = timedelta(days=3 * 365)
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
DOCUMENT_TYPES = frozenset({"application/pdf", "image/jpeg", "image/png"})


@dataclass(frozen=True)
class NewSubject:
    surname: str
    given_name: str
    patronymic: str | None
    surname_latin: str | None
    given_name_latin: str | None
    birth_date: date
    citizenships: tuple[str, ...]
    declared_no_interests: bool
    emails: tuple[str, ...] = ()  # declared by the candidate; checked for breach exposure
    profiles: tuple[str, ...] = ()  # public profile pages the candidate declared
    usernames: tuple[str, ...] = ()  # names the candidate uses online


@dataclass(frozen=True)
class NewClaim:
    organisation: str
    country: str
    registration_number: str | None
    role: ClaimRole
    position_title: str | None
    start: date
    end: date | None
    website: str | None = None  # the organisation's website, as the candidate gives it


@dataclass(frozen=True)
class NewCase:
    position: str
    purpose: str
    legal_basis: str
    retention_until: date | None
    subject: NewSubject
    claims: tuple[NewClaim, ...]


@dataclass(frozen=True)
class Document:
    data: bytes
    media_type: str
    file_name: str


@dataclass(frozen=True)
class ConsentInput:
    given_on: date
    scopes: tuple[str, ...]
    document: Document | None


def create_case(session: Session, actor: Actor, new: NewCase, now: datetime) -> uuid.UUID:
    today = now.date()
    retention = new.retention_until or today + DEFAULT_RETENTION
    if not today < retention <= today + MAX_RETENTION:
        raise InvalidInputError("retention_until must be after today and within three years")
    _check_subject(new.subject, today)
    for claim in new.claims:
        _check_claim(claim, today)
    websites = [normalize_domain(claim.website) if claim.website else None for claim in new.claims]
    usernames = _usernames(new.subject)
    case = Case(
        id=uuid.uuid4(),
        reference=f"VET-{today:%Y}-{uuid.uuid4().hex[:6].upper()}",
        position=_required(new.position, "position"),
        purpose=_required(new.purpose, "purpose"),
        legal_basis=_required(new.legal_basis, "legal_basis"),
        owner_id=actor.id,
        status="open",
        retention_until=retention,
        created_at=now,
    )
    session.add(case)
    session.flush()
    subject = new.subject
    session.add(
        Subject(
            case_id=case.id,
            surname=subject.surname.strip(),
            given_name=subject.given_name.strip(),
            patronymic=_optional(subject.patronymic),
            surname_latin=_optional(subject.surname_latin),
            given_name_latin=_optional(subject.given_name_latin),
            birth_date=subject.birth_date,
            citizenships=sorted(set(subject.citizenships)),
            declared_no_interests=subject.declared_no_interests,
            emails=_emails(subject.emails),
            profiles=_profiles(subject.profiles),
        )
    )
    for claim, website in zip(new.claims, websites, strict=True):
        session.add(
            Claim(
                id=uuid.uuid4(),
                case_id=case.id,
                organisation=claim.organisation.strip(),
                country=claim.country,
                registration_number=_optional(claim.registration_number),
                role=claim.role.value,
                position_title=_optional(claim.position_title),
                start_date=claim.start,
                end_date=claim.end,
                website=website,
            )
        )
    declared = [("username", name) for name in usernames] + [
        ("domain", domain) for domain in dict.fromkeys(filter(None, websites))
    ]
    for kind, value in declared:
        session.add(
            Identifier(
                id=uuid.uuid4(),
                case_id=case.id,
                kind=kind,
                value=value,
                origin="declared",
                note=None,
                added_by=actor.id,
                added_at=now,
            )
        )
    audit.append(
        session,
        actor_id=actor.id,
        action="case.created",
        case_id=case.id,
        details={"claims": len(new.claims), "identifiers": len(declared)},
        now=now,
    )
    return case.id


def _usernames(subject: NewSubject) -> list[str]:
    """The usernames the candidate gave, and those in the profile addresses they gave on
    platforms the program knows; one entry for names that differ only in case."""
    if len(subject.usernames) > MAX_CONTACTS:
        raise InvalidInputError(f"at most {MAX_CONTACTS} usernames")
    names = [normalize_username(value) for value in subject.usernames]
    names += [found[1] for found in map(platform_of, subject.profiles) if found is not None]
    first: dict[str, str] = {}
    for name in names:
        first.setdefault(name.lower(), name)
    return list(first.values())


def _check_subject(subject: NewSubject, today: date) -> None:
    _required(subject.surname, "surname")
    _required(subject.given_name, "given_name")
    age = (today - subject.birth_date).days / 365.25
    if not 14 <= age <= 100:
        raise InvalidInputError("birth_date gives an age outside 14 to 100 years")
    if not subject.citizenships or not all(_is_country(code) for code in subject.citizenships):
        raise InvalidInputError("citizenships must be ISO 3166-1 alpha-2 codes such as UA")


def _check_claim(claim: NewClaim, today: date) -> None:
    _required(claim.organisation, "organisation")
    if not _is_country(claim.country):
        raise InvalidInputError(f"claim country {claim.country!r} is not an ISO code such as UA")
    if claim.start > today or (claim.end is not None and claim.end < claim.start):
        raise InvalidInputError("a claim starts in the past and does not end before it starts")


def _is_country(code: str) -> bool:
    return len(code) == 2 and code.isascii() and code.isalpha() and code.isupper()


def _required(value: str, name: str) -> str:
    if not value.strip():
        raise InvalidInputError(f"{name} must not be empty")
    return value.strip()


def _optional(value: str | None) -> str | None:
    return value.strip() or None if value else None


def visible_case(session: Session, actor: Actor, case_id: uuid.UUID) -> Case:
    """The case, if this actor may see it; otherwise "not found", as if it did not exist."""
    case = session.get(Case, case_id)
    if case is None or not (actor.is_supervisor or case.owner_id == actor.id):
        raise NotFoundError("no such case")
    return case


def editable_case(session: Session, actor: Actor, case_id: uuid.UUID) -> Case:
    case = visible_case(session, actor, case_id)
    if case.status == "approved":
        raise ConflictError("the case is approved and can no longer change")
    return case


@dataclass(frozen=True)
class CaseSummary:
    id: uuid.UUID
    reference: str
    position: str
    status: str
    owner_id: uuid.UUID
    created_at: datetime
    retention_until: date


def list_cases(session: Session, actor: Actor) -> list[CaseSummary]:
    query = select(Case).order_by(Case.created_at.desc())
    if not actor.is_supervisor:
        query = query.where(Case.owner_id == actor.id)
    return [
        CaseSummary(
            c.id, c.reference, c.position, c.status, c.owner_id, c.created_at, c.retention_until
        )
        for c in session.scalars(query)
    ]


def record_consent(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    consent: ConsentInput,
    *,
    blobs: BlobStore,
    policy: Policy,
    now: datetime,
) -> None:
    """Record the candidate's written consent. Screening refuses to run without one."""
    case = editable_case(session, actor, case_id)
    scopes = sorted(set(consent.scopes))
    if not scopes or set(scopes) - set(policy.consent_scopes):
        raise InvalidInputError(f"consent scopes must be some of {sorted(policy.consent_scopes)}")
    if consent.given_on > now.date():
        raise InvalidInputError("consent cannot be given in the future")
    document_id = (
        _store_document(session, case.id, consent.document, blobs, now)
        if consent.document
        else None
    )
    existing = session.get(Consent, case.id)
    if existing is not None:
        session.delete(existing)
        session.flush()
    session.add(
        Consent(
            case_id=case.id,
            given_on=consent.given_on,
            scopes=scopes,
            document_id=document_id,
            recorded_by=actor.id,
            recorded_at=now,
        )
    )
    audit.append(
        session,
        actor_id=actor.id,
        action="consent.recorded",
        case_id=case.id,
        details={"scopes": scopes, "document": document_id is not None},
        now=now,
    )


def _store_document(
    session: Session, case_id: uuid.UUID, document: Document, blobs: BlobStore, now: datetime
) -> uuid.UUID:
    if document.media_type not in DOCUMENT_TYPES:
        raise InvalidInputError(f"a consent document must be one of {sorted(DOCUMENT_TYPES)}")
    if not 0 < len(document.data) <= MAX_DOCUMENT_BYTES:
        raise InvalidInputError("a consent document must be between 1 byte and 10 MB")
    signatures = {
        "application/pdf": b"%PDF-",
        "image/jpeg": b"\xff\xd8\xff",
        "image/png": b"\x89PNG\r\n\x1a\n",
    }
    if not document.data.startswith(signatures[document.media_type]):
        raise InvalidInputError(f"the document's content is not {document.media_type}")
    digest = blobs.put(document.data)
    evidence = Evidence(
        id=uuid.uuid4(),
        case_id=case_id,
        sha256=digest,
        size_bytes=len(document.data),
        media_type=document.media_type,
        kind="document",
        source="candidate",
        locator="upload",
        retrieved_at=now,
        description="Signed consent form",
    )
    session.add(evidence)
    session.flush()
    return evidence.id


MAX_CONTACTS = 10


def _emails(values: tuple[str, ...]) -> list[str]:
    if len(values) > MAX_CONTACTS:
        raise InvalidInputError(f"at most {MAX_CONTACTS} email addresses")
    return list(dict.fromkeys(check_email(value) for value in values))


def _profiles(values: tuple[str, ...]) -> list[str]:
    if len(values) > MAX_CONTACTS:
        raise InvalidInputError(f"at most {MAX_CONTACTS} profile addresses")
    for value in values:
        parts = urlsplit(value.strip())
        if parts.scheme not in ("http", "https") or not parts.hostname or len(value) > 2048:
            raise InvalidInputError(f"{value!r} is not a web address")
    return list(dict.fromkeys(value.strip() for value in values))


def withdraw_consent(session: Session, actor: Actor, case_id: uuid.UUID, now: datetime) -> None:
    case = editable_case(session, actor, case_id)
    consent = session.get(Consent, case.id)
    if consent is None or consent.withdrawn_at is not None:
        raise ConflictError("there is no consent in force to withdraw")
    consent.withdrawn_at = now
    audit.append(
        session, actor_id=actor.id, action="consent.withdrawn", case_id=case.id, details={}, now=now
    )
    _stop_watch(session, case.id, "consent_withdrawn", actor.id, now)


def _stop_watch(
    session: Session, case_id: uuid.UUID, reason: str, actor_id: uuid.UUID, now: datetime
) -> None:
    """Monitoring ends with the consent or the case; the scheduler would stop it too, but
    not before its next run."""
    watch = session.get(Watch, case_id)
    if watch is None or not watch.active:
        return
    watch.active = False
    watch.stopped_reason = reason
    watch.updated_at = now
    audit.append(
        session,
        actor_id=actor_id,
        action="watch.stopped",
        case_id=case_id,
        details={"reason": reason},
        now=now,
    )


def active_consent(session: Session, case_id: uuid.UUID) -> Consent:
    consent = session.get(Consent, case_id)
    if consent is None or consent.withdrawn_at is not None:
        raise ConflictError(
            "no consent is in force for this case: record the candidate's consent before screening"
        )
    return consent


def latest_screening(session: Session, case_id: uuid.UUID) -> Screening | None:
    return session.scalars(
        select(Screening)
        .where(Screening.case_id == case_id)
        .order_by(Screening.started_at.desc())
        .limit(1)
    ).first()


def approve_case(session: Session, actor: Actor, case_id: uuid.UUID, now: datetime) -> None:
    """A supervisor's sign-off. Every match of the latest screening, every monitoring hit
    and every image must be decided first."""
    if not actor.is_supervisor:
        raise ForbiddenError("only a supervisor can approve a case")
    case = editable_case(session, actor, case_id)
    if case.owner_id == actor.id:
        raise ForbiddenError("a case is approved by someone other than the analyst who ran it")
    screening = latest_screening(session, case.id)
    if screening is None:
        raise ConflictError("the case has not been screened")
    pending = (
        session.scalar(
            select(func.count())
            .select_from(Match)
            .where(Match.screening_id == screening.id, Match.status == "pending")
        )
        or 0
    )
    if pending:
        raise ConflictError(f"{pending} matches still wait for a decision")
    pending_hits = (
        session.scalar(
            select(func.count())
            .select_from(Hit)
            .where(Hit.case_id == case.id, Hit.status == "pending")
        )
        or 0
    )
    if pending_hits:
        raise ConflictError(f"{pending_hits} monitoring hits still wait for a decision")
    pending_images = (
        session.scalar(
            select(func.count())
            .select_from(Image)
            .where(Image.case_id == case.id, Image.status == "pending")
        )
        or 0
    )
    if pending_images:
        raise ConflictError(f"{pending_images} images still wait for a decision")
    _stop_watch(session, case.id, "case_approved", actor.id, now)
    case.status = "approved"
    case.approved_by = actor.id
    case.approved_at = now
    audit.append(
        session,
        actor_id=actor.id,
        action="case.approved",
        case_id=case.id,
        details={"screening_id": str(screening.id)},
        now=now,
    )
