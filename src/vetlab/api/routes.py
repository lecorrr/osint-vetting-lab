"""The /v1 routes. Each opens one transaction around one service call."""

import uuid
from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from vetlab.api import schemas
from vetlab.api.deps import RateLimiter, current_actor, get_clock, get_limiter, get_wiring
from vetlab.core.grading import Grade
from vetlab.db.tables import (
    Case,
    Check,
    Claim,
    Consent,
    Evidence,
    Finding,
    Identifier,
    Match,
    Screening,
    Subject,
)
from vetlab.errors import ForbiddenError, InvalidInputError, NotFoundError
from vetlab.services import audit, cases, review, screening
from vetlab.services.cases import (
    MAX_DOCUMENT_BYTES,
    ConsentInput,
    Document,
    NewCase,
    NewClaim,
    NewSubject,
)
from vetlab.services.reports import render_report
from vetlab.services.users import Actor
from vetlab.wiring import Wiring

router = APIRouter(prefix="/v1")
ActorDep = Annotated[Actor, Depends(current_actor)]
WiringDep = Annotated[Wiring, Depends(get_wiring)]
ClockDep = Annotated[Callable[[], datetime], Depends(get_clock)]
LimiterDep = Annotated[RateLimiter, Depends(get_limiter)]


@router.get("/me")
def me(actor: ActorDep) -> schemas.ActorOut:
    return schemas.ActorOut(id=actor.id, username=actor.username, role=actor.role.value)


@router.post("/cases", status_code=status.HTTP_201_CREATED)
def create_case(
    body: schemas.CaseIn, actor: ActorDep, wiring: WiringDep, clock: ClockDep
) -> schemas.CaseOut:
    new = NewCase(
        position=body.position,
        purpose=body.purpose,
        legal_basis=body.legal_basis,
        retention_until=body.retention_until,
        subject=NewSubject(**body.subject.model_dump()),
        claims=tuple(
            NewClaim(
                claim.organisation,
                claim.country,
                claim.registration_number,
                claim.role,
                claim.position_title,
                claim.start,
                claim.end,
                claim.website,
            )
            for claim in body.claims
        ),
    )
    with wiring.sessions.begin() as session:
        case_id = cases.create_case(session, actor, new, clock())
        return _case_out(session, cases.visible_case(session, actor, case_id))


@router.get("/cases")
def list_cases(actor: ActorDep, wiring: WiringDep) -> list[schemas.CaseSummaryOut]:
    with wiring.sessions() as session:
        return [
            schemas.CaseSummaryOut(
                id=c.id,
                reference=c.reference,
                position=c.position,
                status=c.status,
                created_at=c.created_at,
                retention_until=c.retention_until,
            )
            for c in cases.list_cases(session, actor)
        ]


@router.get("/cases/{case_id}")
def get_case(case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep) -> schemas.CaseOut:
    with wiring.sessions() as session:
        return _case_out(session, cases.visible_case(session, actor, case_id))


def _case_out(session: Session, case: Case) -> schemas.CaseOut:
    subject = session.get_one(Subject, case.id)
    consent = session.get(Consent, case.id)
    claims = session.scalars(
        select(Claim).where(Claim.case_id == case.id).order_by(Claim.start_date)
    )
    latest = cases.latest_screening(session, case.id)
    return schemas.CaseOut(
        id=case.id,
        reference=case.reference,
        position=case.position,
        status=case.status,
        created_at=case.created_at,
        retention_until=case.retention_until,
        purpose=case.purpose,
        legal_basis=case.legal_basis,
        owner_id=case.owner_id,
        approved_by=case.approved_by,
        approved_at=case.approved_at,
        subject={
            "surname": subject.surname,
            "given_name": subject.given_name,
            "patronymic": subject.patronymic,
            "surname_latin": subject.surname_latin,
            "given_name_latin": subject.given_name_latin,
            "birth_date": subject.birth_date.isoformat(),
            "citizenships": list(subject.citizenships),
            "declared_no_interests": subject.declared_no_interests,
            "emails": list(subject.emails),
            "profiles": list(subject.profiles),
        },
        claims=[
            schemas.ClaimOut(
                id=c.id,
                organisation=c.organisation,
                country=c.country,
                registration_number=c.registration_number,
                role=c.role,
                position_title=c.position_title,
                start=c.start_date,
                end=c.end_date,
                website=c.website,
            )
            for c in claims
        ],
        identifiers=[
            schemas.IdentifierOut(
                id=i.id,
                kind=i.kind,
                value=i.value,
                origin=i.origin,
                note=i.note,
                added_by=i.added_by,
                added_at=i.added_at,
            )
            for i in session.scalars(
                select(Identifier)
                .where(Identifier.case_id == case.id)
                .order_by(Identifier.kind, Identifier.origin, Identifier.value)
            )
        ],
        consent=schemas.ConsentOut(
            given_on=consent.given_on,
            scopes=list(consent.scopes),
            document_id=consent.document_id,
            withdrawn_at=consent.withdrawn_at,
        )
        if consent
        else None,
        latest_screening_id=latest.id if latest else None,
    )


@router.post("/cases/{case_id}/consent", status_code=status.HTTP_204_NO_CONTENT)
def record_consent(
    case_id: uuid.UUID,
    actor: ActorDep,
    wiring: WiringDep,
    clock: ClockDep,
    given_on: Annotated[date, Form()],
    scopes: Annotated[list[str], Form()],
    document: Annotated[UploadFile | None, File()] = None,
) -> Response:
    upload = None
    if document is not None:
        data = document.file.read(MAX_DOCUMENT_BYTES + 1)
        if len(data) > MAX_DOCUMENT_BYTES:
            raise InvalidInputError("a consent document must be 10 MB or less")
        upload = Document(data, document.content_type or "", document.filename or "consent")
    with wiring.sessions.begin() as session:
        cases.record_consent(
            session,
            actor,
            case_id,
            ConsentInput(given_on, tuple(scopes), upload),
            blobs=wiring.blobs,
            policy=wiring.settings.policy,
            now=clock(),
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/cases/{case_id}/consent/withdrawal", status_code=status.HTTP_204_NO_CONTENT)
def withdraw_consent(
    case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep, clock: ClockDep
) -> Response:
    with wiring.sessions.begin() as session:
        cases.withdraw_consent(session, actor, case_id, clock())
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/cases/{case_id}/screenings", status_code=status.HTTP_201_CREATED)
def run_screening(
    case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep, clock: ClockDep, limiter: LimiterDep
) -> schemas.ScreeningOut:
    limiter.check(f"screening:{actor.id}")
    with wiring.sessions.begin() as session:
        screening_id = screening.run_screening(session, actor, case_id, wiring.tools, clock)
        row = session.get_one(Screening, screening_id)
        matches = (
            session.scalar(
                select(func.count()).select_from(Match).where(Match.screening_id == screening_id)
            )
            or 0
        )
        checks = (
            session.scalar(
                select(func.count()).select_from(Check).where(Check.screening_id == screening_id)
            )
            or 0
        )
        return schemas.ScreeningOut(
            id=row.id,
            started_at=row.started_at,
            finished_at=row.finished_at,
            sources=row.sources,
            matches=matches,
            checks=checks,
        )


@router.get("/cases/{case_id}/matches")
def list_matches(case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep) -> list[schemas.MatchOut]:
    with wiring.sessions() as session:
        return [_match_out(match) for match in review.latest_matches(session, actor, case_id)]


def _match_out(match: Match) -> schemas.MatchOut:
    return schemas.MatchOut(
        id=match.id,
        parent_id=match.parent_id,
        source=match.source,
        target=match.target,
        record=match.record,
        link=match.link,
        score=float(match.score),
        band=match.band,
        reasons=match.reasons,
        evidence_id=match.evidence_id,
        status=match.status,
        decided_by=match.decided_by,
        decided_at=match.decided_at,
        decision_note=match.decision_note,
    )


@router.post("/cases/{case_id}/matches/{match_id}/decision")
def decide_match(
    case_id: uuid.UUID,
    match_id: uuid.UUID,
    body: schemas.DecisionIn,
    actor: ActorDep,
    wiring: WiringDep,
    clock: ClockDep,
) -> schemas.MatchOut:
    with wiring.sessions.begin() as session:
        match = review.decide_match(
            session, actor, case_id, match_id, confirm=body.confirm, reason=body.reason, now=clock()
        )
        return _match_out(match)


@router.get("/cases/{case_id}/checks")
def list_checks(case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep) -> list[schemas.CheckOut]:
    with wiring.sessions() as session:
        return [
            schemas.CheckOut(
                id=c.id,
                claim_id=c.claim_id,
                match_id=c.match_id,
                outcome=c.outcome,
                code=c.code,
                severity=c.severity,
                details=c.details,
                evidence_id=c.evidence_id,
            )
            for c in review.latest_checks(session, actor, case_id)
        ]


@router.post("/cases/{case_id}/findings/draft")
def draft_findings(
    case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep, clock: ClockDep
) -> schemas.DraftedOut:
    with wiring.sessions.begin() as session:
        created = review.draft_findings(session, actor, case_id, wiring.settings.policy, clock())
    return schemas.DraftedOut(created=created)


@router.get("/cases/{case_id}/findings")
def list_findings(
    case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep
) -> list[schemas.FindingOut]:
    with wiring.sessions() as session:
        return [
            _finding_out(session, wiring, finding)
            for finding in review.list_findings(session, actor, case_id)
        ]


def _finding_out(session: Session, wiring: Wiring, finding: Finding) -> schemas.FindingOut:
    level = wiring.settings.policy.level(finding.likelihood, finding.impact)
    return schemas.FindingOut(
        id=finding.id,
        category=finding.category,
        title_uk=finding.title_uk,
        title_en=finding.title_en,
        statement_uk=finding.statement_uk,
        statement_en=finding.statement_en,
        grade=f"{finding.reliability}{finding.credibility}",
        likelihood=finding.likelihood,
        impact=finding.impact,
        level=level.id,
        evidence_ids=review.finding_evidence(session, finding.id),
        match_id=finding.match_id,
        check_id=finding.check_id,
        hit_id=finding.hit_id,
    )


def _finding_input(body: schemas.FindingIn) -> review.FindingInput:
    return review.FindingInput(
        category=body.category,
        title_uk=body.title_uk,
        title_en=body.title_en,
        statement_uk=body.statement_uk,
        statement_en=body.statement_en,
        grade=Grade.parse(body.grade),
        likelihood=body.likelihood,
        impact=body.impact,
        evidence_ids=tuple(body.evidence_ids),
    )


@router.post("/cases/{case_id}/findings", status_code=status.HTTP_201_CREATED)
def add_finding(
    case_id: uuid.UUID, body: schemas.FindingIn, actor: ActorDep, wiring: WiringDep, clock: ClockDep
) -> schemas.FindingOut:
    with wiring.sessions.begin() as session:
        finding_id = review.add_finding(
            session, actor, case_id, _finding_input(body), wiring.settings.policy, clock()
        )
        return _finding_out(session, wiring, session.get_one(Finding, finding_id))


@router.put("/cases/{case_id}/findings/{finding_id}")
def update_finding(
    case_id: uuid.UUID,
    finding_id: uuid.UUID,
    body: schemas.FindingIn,
    actor: ActorDep,
    wiring: WiringDep,
    clock: ClockDep,
) -> schemas.FindingOut:
    with wiring.sessions.begin() as session:
        review.update_finding(
            session,
            actor,
            case_id,
            finding_id,
            _finding_input(body),
            wiring.settings.policy,
            clock(),
        )
        return _finding_out(session, wiring, session.get_one(Finding, finding_id))


@router.delete("/cases/{case_id}/findings/{finding_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_finding(
    case_id: uuid.UUID, finding_id: uuid.UUID, actor: ActorDep, wiring: WiringDep, clock: ClockDep
) -> Response:
    with wiring.sessions.begin() as session:
        review.delete_finding(session, actor, case_id, finding_id, clock())
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/cases/{case_id}/approval", status_code=status.HTTP_204_NO_CONTENT)
def approve_case(
    case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep, clock: ClockDep
) -> Response:
    with wiring.sessions.begin() as session:
        cases.approve_case(session, actor, case_id, clock())
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/cases/{case_id}/report")
def report(
    case_id: uuid.UUID,
    actor: ActorDep,
    wiring: WiringDep,
    clock: ClockDep,
    limiter: LimiterDep,
    language: Annotated[schemas.ReportLanguage, Query()] = "uk",
    fmt: Annotated[schemas.ReportFormat, Query(alias="format")] = "pdf",
) -> Response:
    limiter.check(f"report:{actor.id}")
    with wiring.sessions.begin() as session:
        rendered = render_report(
            session,
            actor,
            case_id,
            wiring.settings.policy,
            language=language,
            fmt=fmt,
            now=clock(),
            blobs=wiring.blobs,
        )
    suffix = "" if rendered.approved else "-draft"
    name = f"{rendered.reference}-{language}{suffix}.{fmt}"
    return Response(
        rendered.body,
        media_type=rendered.media_type,
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/cases/{case_id}/evidence/{evidence_id}")
def evidence(
    case_id: uuid.UUID, evidence_id: uuid.UUID, actor: ActorDep, wiring: WiringDep, clock: ClockDep
) -> Response:
    with wiring.sessions.begin() as session:
        case = cases.visible_case(session, actor, case_id)
        row = session.get(Evidence, evidence_id)
        if row is None or row.case_id != case.id:
            raise NotFoundError("no such evidence in this case")
        body = wiring.blobs.get(row.sha256)
        audit.append(
            session,
            actor_id=actor.id,
            action="evidence.downloaded",
            case_id=case.id,
            details={"evidence_id": str(row.id)},
            now=clock(),
        )
    return Response(
        body,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{row.id}"',
            "X-Content-SHA256": row.sha256,
            "X-Original-Content-Type": row.media_type,
        },
    )


@router.get("/audit/verification")
def verify_audit(actor: ActorDep, wiring: WiringDep) -> schemas.AuditOut:
    if not actor.is_supervisor:
        raise ForbiddenError("only a supervisor can verify the audit log")
    with wiring.sessions() as session:
        result = audit.verify(session)
    return schemas.AuditOut(
        entries=result.entries, intact=result.broken_at is None, broken_at=result.broken_at
    )
