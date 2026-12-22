"""Screening a case: the candidate against every source the consent covers, then the
organisations those sources link them to, then the candidate's stated history.

Declared email addresses are checked against known data breaches, and the case's websites
and usernames against public records and platforms (see presence). A source outside the
consent is not consulted at all. A source that fails is recorded as
failed and the others carry on; the report lists both, because what was not checked
matters as much as what was found. Decisions on matches carry over to a re-run when the
same record comes back, so a second screening does not undo the review.
"""

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from vetlab.blobs import BlobStore
from vetlab.core.claims import undisclosed_affiliations
from vetlab.core.countries import country_code
from vetlab.core.matching import match_case, match_person
from vetlab.core.model import (
    OWNERSHIP_ROLES,
    Band,
    ClaimRole,
    MatchAssessment,
    OrgRecord,
    PersonName,
    PersonQuery,
    PersonRecord,
    Reason,
    ReasonCode,
)
from vetlab.core.orgs import looks_like_org
from vetlab.core.risk import Policy
from vetlab.core.translit import romanize_uk, skeleton
from vetlab.db import registry
from vetlab.db.registry import EdrCompanyRow, EdrRoleRow, SnapshotInfo
from vetlab.db.tables import Claim, Consent, Identifier, Match, Screening, Subject
from vetlab.errors import SourceError
from vetlab.services import audit, linking, verification
from vetlab.services.cases import active_consent, editable_case, latest_screening
from vetlab.services.presence import PRESENCE_SOURCES, PresenceRun, PresenceTools
from vetlab.services.recording import Recorder
from vetlab.services.users import Actor
from vetlab.sources.companies_house import Appointment, CompaniesHouse, OfficerHit
from vetlab.sources.companies_house import claim_role as officer_claim_role
from vetlab.sources.courtlistener import CourtListener
from vetlab.sources.hibp import Breach, Hibp

OPENSANCTIONS = "opensanctions"
EDR = "ua_edr"
COMPANIES_HOUSE = "gb_companies_house"
COURTLISTENER = "us_courtlistener"
HIBP = "hibp"
SCREENING_SOURCES = (EDR, COMPANIES_HOUSE, COURTLISTENER, OPENSANCTIONS, HIBP, *PRESENCE_SOURCES)
MAX_OFFICERS_FOLLOWED = 5
_MATCHED = frozenset({Band.STRONG, Band.POSSIBLE})


@dataclass(frozen=True)
class ScreeningTools:
    blobs: BlobStore
    policy: Policy
    companies_house: CompaniesHouse | None
    courtlistener: CourtListener | None
    hibp: Hibp | None = None
    presence: PresenceTools = field(default_factory=PresenceTools)


def person_query(subject: Subject) -> PersonQuery:
    names = [PersonName(subject.surname, subject.given_name, subject.patronymic)]
    if subject.surname_latin and subject.given_name_latin:
        names.append(PersonName(subject.surname_latin, subject.given_name_latin))
    return PersonQuery(tuple(names), subject.birth_date, frozenset(subject.citizenships))


def latin_names(subject: Subject) -> list[tuple[str, str]]:
    """(given name, surname) in Latin: the passport spelling, then the official romanisation."""
    names = (
        [(subject.given_name_latin, subject.surname_latin)]
        if (subject.given_name_latin and subject.surname_latin)
        else []
    )
    names.append((romanize_uk(subject.given_name), romanize_uk(subject.surname)))
    return list(dict.fromkeys(names))


def _breach_record(breach: Breach) -> dict[str, object]:
    return {
        "name": breach.name,
        "title": breach.title,
        "domain": breach.domain,
        "breach_date": breach.breach_date,
        "pwn_count": breach.pwn_count,
        "data_classes": list(breach.data_classes),
        "verified": breach.verified,
        "fabricated": breach.fabricated,
        "spam_list": breach.spam_list,
        "malware": breach.malware,
    }


def run_screening(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    tools: ScreeningTools,
    clock: Callable[[], datetime],
) -> uuid.UUID:
    case = editable_case(session, actor, case_id)
    consent = active_consent(session, case.id)
    previous = latest_screening(session, case.id)
    started = clock()
    screening = Screening(
        id=uuid.uuid4(),
        case_id=case.id,
        run_by=actor.id,
        started_at=started,
        finished_at=started,
        sources={},
    )
    session.add(screening)
    session.flush()
    run = _Run(
        session,
        tools,
        consent,
        session.get_one(Subject, case.id),
        list(session.scalars(select(Claim).where(Claim.case_id == case.id))),
        list(
            session.scalars(
                select(Identifier)
                .where(Identifier.case_id == case.id)
                .order_by(Identifier.kind, Identifier.value)
            )
        ),
        Recorder(session, tools.blobs, case.id, screening.id, started),
    )
    run.execute()
    carried = _carry_over(session, previous, run.recorder.matches)
    screening.finished_at = clock()
    screening.sources = run.outcomes
    if case.status == "open":
        case.status = "screened"
    audit.append(
        session,
        actor_id=actor.id,
        action="screening.completed",
        case_id=case.id,
        details={
            "screening_id": str(screening.id),
            "sources": [f"{key}:{value['status']}" for key, value in sorted(run.outcomes.items())],
            "matches": len(run.recorder.matches),
            "checks": len(run.recorder.checks),
            "decisions_carried": carried,
        },
        now=screening.finished_at,
    )
    return screening.id


@dataclass
class _Run:
    session: Session
    tools: ScreeningTools
    consent: Consent
    subject: Subject
    claims: list[Claim]
    identifiers: list[Identifier]
    recorder: Recorder
    outcomes: dict[str, dict[str, Any]] = field(default_factory=dict)
    linked: dict[str, linking.LinkedOrg] = field(default_factory=dict)
    snapshots: dict[str, SnapshotInfo] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.query = person_query(self.subject)
        self.presence = PresenceRun(
            self.session,
            self.recorder,
            self.tools.presence,
            self.identifiers,
            self.query,
            self.subject.profiles,
        )

    def execute(self) -> None:
        steps: list[tuple[str, Callable[[], int]]] = [
            (EDR, self._screen_edr),
            (COMPANIES_HOUSE, self._screen_companies_house),
            (COURTLISTENER, self._screen_courts),
            (OPENSANCTIONS, self._screen_sanctions),
            (HIBP, self._screen_breaches),
            *((source, self.presence.step(source)) for source in PRESENCE_SOURCES),
        ]
        ran = {source for source, step in steps if self._attempt(source, step)}
        self._presence_done(ran)
        linked = list(self.linked.values())
        if OPENSANCTIONS in ran:
            with self.session.begin_nested():
                linked_matches = linking.screen_linked(
                    self.session, self.recorder, self.snapshots[OPENSANCTIONS], linked
                )
            self.outcomes[OPENSANCTIONS]["linked_matches"] = linked_matches
        linking.hostile_links(self.recorder, linked, self.tools.policy.hostile_states)
        verification.verify_claims(
            self.session,
            self.recorder,
            self.claims,
            self.query,
            edr=self.snapshots.get(EDR) if EDR in ran else None,
            companies_house=self.tools.companies_house if COMPANIES_HOUSE in ran else None,
        )
        claims = [verification.core_claim(claim) for claim in self.claims]
        for check in undisclosed_affiliations(claims, [org.affiliation() for org in linked]):
            self.recorder.check(check, match_id=uuid.UUID(check.match_key or ""))

    def _attempt(self, source: str, step: Callable[[], int]) -> bool:
        if self.tools.policy.source(source).consent_scope not in self.consent.scopes:
            self.outcomes[source] = {"status": "skipped", "reason": "outside_consent"}
            return False
        reason = self._unavailable(source)
        if reason:
            self.outcomes[source] = {"status": "skipped", "reason": reason}
            return False
        try:
            with self.session.begin_nested():
                found = step()
        except SourceError as error:
            self.outcomes[source] = {
                "status": "failed",
                "reason": "source_error",
                "detail": str(error),
            }
            return False
        self.outcomes[source] = {"status": "ok", "matches": found}
        snapshot = self.snapshots.get(source)
        if snapshot is not None:
            self.outcomes[source]["snapshot"] = snapshot.sha256
        return True

    def _presence_done(self, ran: set[str]) -> None:
        for source, lookups in self.presence.lookups.items():
            if source in ran:
                self.outcomes[source]["lookups"] = lookups
        attempted = {
            source for source, outcome in self.outcomes.items() if outcome["status"] != "skipped"
        }
        self.presence.finish(attempted, self.claims, self.recorder.started_at.date())

    def _unavailable(self, source: str) -> str | None:
        if source in PRESENCE_SOURCES:
            return self.presence.unavailable(source)
        if source in (OPENSANCTIONS, EDR):
            snapshot = registry.active_snapshot(self.session, source)
            if snapshot is None:
                return "not_imported"
            self.snapshots[source] = snapshot
            return None
        if source == HIBP:
            if self.tools.hibp is None:
                return "not_configured"
            return None if self.subject.emails else "no_emails"
        tool = self.tools.companies_house if source == COMPANIES_HOUSE else self.tools.courtlistener
        return None if tool is not None else "not_configured"

    def _screen_sanctions(self) -> int:
        snapshot = self.snapshots[OPENSANCTIONS]
        folded = [skeleton(f"{name.surname} {name.given}") for name in self.query.names]
        created = 0
        for row in registry.search_sanctions(self.session, snapshot.id, folded, person=True):
            assessment = match_person(
                self.query,
                PersonRecord((row.name, *row.aliases), row.birth_dates, frozenset(row.countries)),
            )
            if assessment.band is Band.NONE:
                continue
            record = linking.sanctions_record(row)
            evidence = self.recorder.record_evidence(
                OPENSANCTIONS,
                snapshot,
                f"opensanctions:{row.entity_id}",
                record,
                "Sanctions or PEP list entry",
            )
            self.recorder.match(
                source=OPENSANCTIONS,
                target="person",
                record_ref=row.entity_id,
                record=record,
                assessment=assessment,
                evidence_id=evidence,
            )
            created += 1
        return created

    def _screen_breaches(self) -> int:
        """Each declared address that appears in a breach becomes one match listing them
        all. The address is the candidate's own, so the match is strong; the analyst still
        decides whether the breaches matter."""
        hibp = self.tools.hibp
        if hibp is None:
            raise SourceError(HIBP, "not configured")
        created = 0
        for email in self.subject.emails:
            breaches, fetched = hibp.breaches(email)
            evidence = self.recorder.api_evidence(HIBP, fetched, "Breach search")
            if not breaches:
                continue
            reason = Reason(ReasonCode.EMAIL_IN_BREACH, {"email": email, "breaches": len(breaches)})
            self.recorder.match(
                source=HIBP,
                target="email",
                record_ref=email,
                record={"email": email, "breaches": [_breach_record(b) for b in breaches]},
                assessment=MatchAssessment(1.0, Band.STRONG, (reason,), email),
                evidence_id=evidence,
            )
            created += 1
        return created

    def _screen_edr(self) -> int:
        snapshot = self.snapshots[EDR]
        folded = [skeleton(name.full()) for name in self.query.names] + [
            skeleton(f"{name.surname} {name.given}") for name in self.query.names
        ]
        created = 0
        companies: dict[str, EdrCompanyRow] = {}
        for role in registry.search_edr_roles(self.session, snapshot.id, folded):
            if role.code or looks_like_org(role.name):
                continue
            citizenship = country_code(role.citizenship or "")
            assessment = match_person(
                self.query,
                PersonRecord(
                    (role.name,), countries=frozenset({citizenship}) if citizenship else frozenset()
                ),
            )
            if assessment.band is Band.NONE:
                continue
            company = companies.get(role.edrpou) or registry.edr_company(
                self.session, snapshot.id, role.edrpou
            )
            if company is None:
                continue
            companies[role.edrpou] = company
            match = self._edr_match(snapshot, role, company, assessment)
            created += 1
            if assessment.band in _MATCHED:
                self._link_edr(match, role, company)
        return created

    def _edr_match(
        self,
        snapshot: SnapshotInfo,
        role: EdrRoleRow,
        company: EdrCompanyRow,
        assessment: MatchAssessment,
    ) -> Match:
        evidence = self.recorder.record_evidence(
            EDR,
            snapshot,
            f"ua_edr:{company.edrpou}",
            verification.edr_company_record(company),
            "Company record",
        )
        record = {
            "name": role.name,
            "role": role.kind,
            "position": role.position,
            "citizenship": role.citizenship,
            "share_uah": role.share_uah,
            "share_percent": role.share_percent,
            "company": {
                "edrpou": company.edrpou,
                "name": company.short_name or company.name,
                "status": company.status,
                "registered_on": company.registered_on,
            },
        }
        return self.recorder.match(
            source=EDR,
            target="person",
            record_ref=f"{role.edrpou}:{role.seq}",
            record=record,
            assessment=assessment,
            evidence_id=evidence,
        )

    def _link_edr(self, match: Match, role: EdrRoleRow, company: EdrCompanyRow) -> None:
        """Note the company for the second hop, once, under the candidate's weightiest role
        there: owning part of it matters more to disclosure than running it."""
        relation = verification.edr_claim_role(role)
        key = f"UA-EDR:{company.edrpou}"
        existing = self.linked.get(key)
        if relation is None or (
            existing is not None
            and (ClaimRole(existing.relation) in OWNERSHIP_ROLES or relation not in OWNERSHIP_ROLES)
        ):
            return
        owners = tuple(
            linking.CoOwner(
                other.name,
                linking.is_organisation(other.name, other.code),
                linking.owner_country(other.name, other.citizenship, other.code),
                other.kind,
            )
            for other in company.roles
            if other.kind in ("founder", "beneficiary")
            and other.seq != role.seq
            and linking.is_someone_else(self.query, other.name)
        )
        self.linked[key] = linking.LinkedOrg(
            match,
            relation.value,
            company.short_name or company.name,
            (company.name,),
            f"UA-EDR:{company.edrpou}",
            "UA",
            owners,
        )

    def _screen_companies_house(self) -> int:
        house = self.tools.companies_house
        if house is None:
            raise SourceError(COMPANIES_HOUSE, "not configured")
        created = 0
        followed = 0
        seen: set[str] = set()
        for given, surname in latin_names(self.subject):
            hits, fetched = house.search_officers(f"{given} {surname}")
            search_evidence = self.recorder.api_evidence(COMPANIES_HOUSE, fetched, "Officer search")
            for hit in hits:
                key = hit.appointments_path or hit.name
                if key in seen:
                    continue
                seen.add(key)
                assessment = match_person(
                    self.query, PersonRecord((hit.name,), (hit.birth,) if hit.birth else ())
                )
                if assessment.band is Band.NONE:
                    continue
                follow = assessment.band in _MATCHED and followed < MAX_OFFICERS_FOLLOWED
                followed += int(follow)
                self._officer_match(house, hit, assessment, search_evidence, follow)
                created += 1
        return created

    def _officer_match(
        self,
        house: CompaniesHouse,
        hit: OfficerHit,
        assessment: MatchAssessment,
        search_evidence: uuid.UUID,
        follow: bool,
    ) -> None:
        evidence = search_evidence
        appointments: list[Appointment] = []
        if follow and hit.appointments_path:
            appointments, fetched = house.appointments(hit.appointments_path)
            evidence = self.recorder.api_evidence(COMPANIES_HOUSE, fetched, "Officer appointments")
        record = {
            "name": hit.name,
            "birth": hit.birth,
            "appointment_count": hit.appointment_count,
            "appointments": [
                {
                    "company": a.company_name,
                    "number": a.company_number,
                    "role": a.role,
                    "appointed_on": a.appointed_on,
                    "resigned_on": a.resigned_on,
                }
                for a in appointments
            ],
        }
        match = self.recorder.match(
            source=COMPANIES_HOUSE,
            target="person",
            record_ref=hit.appointments_path or hit.name,
            record=record,
            assessment=assessment,
            evidence_id=evidence,
        )
        for appointment in appointments:
            if officer_claim_role(appointment.role) is not ClaimRole.DIRECTOR:
                continue
            number = appointment.company_number or ""
            key = f"GB-COH:{number}"
            if number and key not in self.linked:
                self.linked[key] = linking.LinkedOrg(
                    match,
                    ClaimRole.DIRECTOR.value,
                    appointment.company_name,
                    (),
                    f"GB-COH:{number}",
                    "GB",
                )

    def _screen_courts(self) -> int:
        courts = self.tools.courtlistener
        if courts is None:
            raise SourceError(COURTLISTENER, "not configured")
        known = [OrgRecord((claim.organisation,)) for claim in self.claims]
        created = 0
        seen: set[int | None] = set()
        for surname in dict.fromkeys(surname for _, surname in latin_names(self.subject)):
            hits, fetched = courts.search_case_names(surname)
            evidence = self.recorder.api_evidence(COURTLISTENER, fetched, "Case-name search")
            for hit in hits:
                if hit.cluster_id in seen:
                    continue
                seen.add(hit.cluster_id)
                assessment = match_case(self.query, hit.case_name, known)
                if assessment.band is Band.NONE:
                    continue
                record = {
                    "case_name": hit.case_name,
                    "court": hit.court,
                    "date_filed": hit.date_filed,
                    "docket_number": hit.docket_number,
                    "url": hit.url,
                }
                self.recorder.match(
                    source=COURTLISTENER,
                    target="person",
                    record_ref=f"cluster:{hit.cluster_id}",
                    record=record,
                    assessment=assessment,
                    evidence_id=evidence,
                )
                created += 1
        return created


def _match_key(match: Match) -> str:
    return json.dumps(
        [match.source, match.target, match.record_ref, match.link],
        sort_keys=True,
        ensure_ascii=False,
    )


def _carry_over(session: Session, previous: Screening | None, matches: list[Match]) -> int:
    """Copy decisions from the previous run onto the same records found again."""
    if previous is None:
        return 0
    decided = {
        _match_key(match): match
        for match in session.scalars(
            select(Match).where(Match.screening_id == previous.id, Match.status != "pending")
        )
    }
    carried = 0
    for match in matches:
        earlier = decided.get(_match_key(match))
        if earlier is not None:
            match.status = earlier.status
            match.decided_by = earlier.decided_by
            match.decided_at = earlier.decided_at
            match.decision_note = earlier.decision_note
            carried += 1
    return carried
