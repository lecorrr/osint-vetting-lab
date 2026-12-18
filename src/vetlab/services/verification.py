"""The candidate's stated history against the registers this screening consulted."""

import uuid
from collections.abc import Sequence

from sqlalchemy.orm import Session

from vetlab.core.claims import (
    Check,
    CheckCode,
    CheckOutcome,
    OrgFacts,
    OrgPerson,
    claim_identifier,
    verify_claim,
)
from vetlab.core.claims import Claim as CoreClaim
from vetlab.core.matching import match_org
from vetlab.core.model import Band, ClaimRole, OrgRecord, PersonQuery
from vetlab.db import registry
from vetlab.db.registry import EdrCompanyRow, EdrRoleRow, SnapshotInfo
from vetlab.db.tables import Claim
from vetlab.errors import SourceError
from vetlab.services.recording import Recorder
from vetlab.sources.companies_house import CompaniesHouse, claim_role

EDR = "ua_edr"
COMPANIES_HOUSE = "gb_companies_house"
# What verification calls the register documents it keeps, read back by the graph.
COMPANY_RECORD = "Company record"
COMPANY_PROFILE = "Company profile"
COMPANY_OFFICERS = "Company officers"
_ROLE_CODES = frozenset(
    {
        CheckCode.ROLE_ON_REGISTER,
        CheckCode.ROLE_NOT_ON_REGISTER,
        CheckCode.ROLE_PERIOD_DIFFERS,
        CheckCode.ROLE_NOT_RECORDED_BY_REGISTER,
    }
)
_EDR_ROLES = frozenset({ClaimRole.FOUNDER, ClaimRole.BENEFICIAL_OWNER, ClaimRole.DIRECTOR})

type Evidenced = list[tuple[Check, uuid.UUID | None]]


def core_claim(claim: Claim) -> CoreClaim:
    return CoreClaim(
        str(claim.id),
        claim.organisation,
        claim.country,
        claim.registration_number,
        ClaimRole(claim.role),
        claim.start_date,
        claim.end_date,
    )


def edr_claim_role(role: EdrRoleRow) -> ClaimRole | None:
    """The claim role an entry in the Ukrainian register amounts to."""
    return edr_role(role.kind, role.position)


def edr_role(kind: str, position: str | None) -> ClaimRole | None:
    """The claim role of a register entry's kind; of the signers only the head counts."""
    if kind == "founder":
        return ClaimRole.FOUNDER
    if kind == "beneficiary":
        return ClaimRole.BENEFICIAL_OWNER
    if kind == "member" or (kind == "signer" and position == "керівник"):
        return ClaimRole.DIRECTOR
    return None


def edr_company_record(company: EdrCompanyRow) -> dict[str, object]:
    return {
        "edrpou": company.edrpou,
        "name": company.name,
        "short_name": company.short_name,
        "legal_form": company.legal_form,
        "status": company.status,
        "registration": company.registration,
        "registered_on": company.registered_on,
        "capital_uah": company.capital_uah,
        "beneficiary_absence": company.beneficiary_absence,
        "roles": [
            {
                "kind": role.kind,
                "name": role.name,
                "citizenship": role.citizenship,
                "code": role.code,
                "share_uah": role.share_uah,
                "share_percent": role.share_percent,
                "position": role.position,
            }
            for role in company.roles
        ],
    }


def verify_claims(
    session: Session,
    recorder: Recorder,
    claims: Sequence[Claim],
    query: PersonQuery,
    *,
    edr: SnapshotInfo | None,
    companies_house: CompaniesHouse | None,
) -> int:
    """Check each claim; `edr` and `companies_house` are None when they were not consulted."""
    created = 0
    for claim in claims:
        core = core_claim(claim)
        try:
            checks = _checks(session, recorder, core, query, edr, companies_house)
        except SourceError:
            checks = [(_not_consulted(core, COMPANIES_HOUSE, "failed"), None)]
        for check, evidence_id in checks:
            recorder.check(check, claim_id=claim.id, evidence_id=evidence_id)
            created += 1
    return created


def _checks(
    session: Session,
    recorder: Recorder,
    claim: CoreClaim,
    query: PersonQuery,
    edr: SnapshotInfo | None,
    house: CompaniesHouse | None,
) -> Evidenced:
    if claim.country == "UA":
        if edr is None:
            return [(_not_consulted(claim, EDR, "skipped"), None)]
        facts, evidence = _edr_facts(session, recorder, edr, claim)
        return [(check, evidence) for check in verify_claim(claim, facts, query)]
    if claim.country == "GB":
        if house is None:
            return [(_not_consulted(claim, COMPANIES_HOUSE, "skipped"), None)]
        if not claim.registration_number:
            return [
                (
                    Check(
                        CheckOutcome.NOT_VERIFIABLE,
                        CheckCode.REGISTRATION_NUMBER_MISSING,
                        None,
                        claim_key=claim.key,
                        values={"register": COMPANIES_HOUSE},
                    ),
                    None,
                )
            ]
        facts, profile, officers = _companies_house_facts(
            recorder, house, claim.registration_number
        )
        return [
            (check, officers if check.code in _ROLE_CODES else profile)
            for check in verify_claim(claim, facts, query)
        ]
    return [(check, None) for check in verify_claim(claim, None, query)]


def _not_consulted(claim: CoreClaim, register: str, reason: str) -> Check:
    return Check(
        CheckOutcome.NOT_VERIFIABLE,
        CheckCode.REGISTER_NOT_CONSULTED,
        None,
        claim_key=claim.key,
        values={"register": register, "reason": reason},
    )


def find_edr_company(
    session: Session, snapshot: SnapshotInfo, organisation: str, identifier: str | None
) -> EdrCompanyRow | None:
    """By register code when the candidate gave one, else the best match by name."""
    if identifier:
        return registry.edr_company(session, snapshot.id, identifier.split(":", 1)[1])
    query = OrgRecord((organisation,), countries=frozenset({"UA"}))
    best: tuple[float, EdrCompanyRow] | None = None
    for company in registry.search_edr_companies(session, snapshot.id, organisation):
        names = tuple(name for name in (company.name, company.short_name) if name)
        assessment = match_org(query, OrgRecord(names, countries=frozenset({"UA"})))
        if assessment.band in (Band.STRONG, Band.POSSIBLE) and (
            best is None or assessment.score > best[0]
        ):
            best = (assessment.score, company)
    return best[1] if best else None


def _edr_facts(
    session: Session, recorder: Recorder, snapshot: SnapshotInfo, claim: CoreClaim
) -> tuple[OrgFacts, uuid.UUID | None]:
    company = find_edr_company(session, snapshot, claim.organisation, claim_identifier(claim))
    if company is None:
        return OrgFacts(register=EDR, found=False), None
    people = tuple(
        OrgPerson(role.name, mapped)
        for role in company.roles
        if (mapped := edr_claim_role(role)) is not None
    )
    facts = OrgFacts(
        register=EDR,
        found=True,
        name=company.short_name or company.name,
        identifier=f"UA-EDR:{company.edrpou}",
        registered_on=company.registered_on,
        status=company.status,
        people=people,
        recorded_roles=_EDR_ROLES,
    )
    evidence = recorder.record_evidence(
        EDR, snapshot, f"ua_edr:{company.edrpou}", edr_company_record(company), COMPANY_RECORD
    )
    return facts, evidence


def _companies_house_facts(
    recorder: Recorder, house: CompaniesHouse, number: str
) -> tuple[OrgFacts, uuid.UUID, uuid.UUID]:
    profile, fetched = house.company(number)
    profile_evidence = recorder.api_evidence(COMPANIES_HOUSE, fetched, COMPANY_PROFILE)
    if profile is None:
        return OrgFacts(register=COMPANIES_HOUSE, found=False), profile_evidence, profile_evidence
    officers, fetched_officers = house.officers(number)
    officers_evidence = recorder.api_evidence(COMPANIES_HOUSE, fetched_officers, COMPANY_OFFICERS)
    people = tuple(
        OrgPerson(officer.name, ClaimRole.DIRECTOR, officer.appointed_on, officer.resigned_on)
        for officer in officers
        if claim_role(officer.role) is ClaimRole.DIRECTOR
    )
    facts = OrgFacts(
        register=COMPANIES_HOUSE,
        found=True,
        name=profile.name,
        identifier=f"GB-COH:{profile.number}",
        registered_on=profile.created_on,
        dissolved_on=profile.ceased_on,
        status=profile.status,
        people=people,
        recorded_roles=frozenset({ClaimRole.DIRECTOR}),
    )
    return facts, profile_evidence, officers_evidence
