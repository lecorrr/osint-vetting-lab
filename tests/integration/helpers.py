import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from vetlab.core.model import ClaimRole
from vetlab.db.tables import Check, Match
from vetlab.services import cases, review, screening
from vetlab.services.cases import ConsentInput, NewCase, NewClaim, NewSubject
from vetlab.services.screening import ScreeningTools
from vetlab.services.users import Actor
from vetlab.synthetic.world import Candidate
from vetlab.wiring import Wiring

REGISTER_SCOPES = ("company_registers", "court_records", "sanctions_pep")
ALL_SCOPES = (*REGISTER_SCOPES, "breach_exposure", "media", "web_pages", "image_analysis")


def now() -> datetime:
    return datetime.now(UTC)


def new_case(candidate: Candidate, emails: tuple[str, ...] = ()) -> NewCase:
    return NewCase(
        position=candidate.position,
        purpose="Pre-employment vetting (test)",
        legal_basis="Candidate's written consent",
        retention_until=None,
        subject=NewSubject(
            candidate.surname,
            candidate.given_name,
            candidate.patronymic,
            candidate.surname_latin,
            candidate.given_name_latin,
            candidate.birth_date,
            candidate.citizenships,
            candidate.declared_no_interests,
            emails,
        ),
        claims=tuple(
            NewClaim(
                c.organisation,
                c.country,
                c.registration_number,
                ClaimRole(c.role),
                c.position_title,
                c.start,
                c.end,
            )
            for c in candidate.claims
        ),
    )


def open_case(
    wiring: Wiring,
    analyst: Actor,
    candidate: Candidate,
    scopes: tuple[str, ...] = ALL_SCOPES,
    emails: tuple[str, ...] = (),
) -> uuid.UUID:
    with wiring.sessions.begin() as session:
        case_id = cases.create_case(session, analyst, new_case(candidate, emails), now())
        cases.record_consent(
            session,
            analyst,
            case_id,
            ConsentInput(now().date() - timedelta(days=1), scopes, None),
            blobs=wiring.blobs,
            policy=wiring.settings.policy,
            now=now(),
        )
    return case_id


def screen(
    wiring: Wiring,
    tools: ScreeningTools,
    actor: Actor,
    case_id: uuid.UUID,
    clock: Callable[[], datetime],
) -> uuid.UUID:
    with wiring.sessions.begin() as session:
        return screening.run_screening(session, actor, case_id, tools, clock)


def matches_of(wiring: Wiring, actor: Actor, case_id: uuid.UUID) -> list[Match]:
    with wiring.sessions() as session:
        return review.latest_matches(session, actor, case_id)


def checks_of(wiring: Wiring, actor: Actor, case_id: uuid.UUID) -> list[Check]:
    with wiring.sessions() as session:
        return review.latest_checks(session, actor, case_id)


def decide(
    wiring: Wiring,
    actor: Actor,
    case_id: uuid.UUID,
    match: Match,
    confirm: bool,
    clock: Callable[[], datetime],
) -> None:
    with wiring.sessions.begin() as session:
        review.decide_match(
            session,
            actor,
            case_id,
            match.id,
            confirm=confirm,
            reason="Reviewed against the record and the candidate's file.",
            now=clock(),
        )
