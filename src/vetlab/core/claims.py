"""Checking a candidate's stated history against what registers record.

Each claim ("founder of X from 2017", "director of Y from 2019") is compared with the facts
a register holds about the organisation. The outcome is one of three: the register
confirms it, the register contradicts it, or the register cannot say (Companies House lists
officers, not employees; there is no register here for that country). Saying which of the
three applies, and why, matters as much as the discrepancies themselves.

Affiliations found in registers that the candidate did not declare are checked here too.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

from vetlab.core.identifiers import normalize_edrpou, normalize_uk_company_number
from vetlab.core.matching import match_org, match_person
from vetlab.core.model import (
    OWNERSHIP_ROLES,
    Band,
    ClaimRole,
    OrgRecord,
    PersonQuery,
    PersonRecord,
)

ROLE_PERIOD_TOLERANCE_DAYS = 183
_MATCHED = frozenset({Band.STRONG, Band.POSSIBLE})


class CheckOutcome(StrEnum):
    CONFIRMED = "confirmed"
    DISCREPANCY = "discrepancy"
    NOT_VERIFIABLE = "not_verifiable"


class CheckCode(StrEnum):
    ORGANISATION_REGISTERED = "organisation_registered"
    ROLE_ON_REGISTER = "role_on_register"
    ORGANISATION_NOT_FOUND = "organisation_not_found"
    STARTED_BEFORE_REGISTRATION = "started_before_registration"
    ENDED_AFTER_DISSOLUTION = "ended_after_dissolution"
    ROLE_NOT_ON_REGISTER = "role_not_on_register"
    ROLE_PERIOD_DIFFERS = "role_period_differs"
    ROLE_NOT_RECORDED_BY_REGISTER = "role_not_recorded_by_register"
    NO_REGISTER_FOR_COUNTRY = "no_register_for_country"
    UNDISCLOSED_AFFILIATION = "undisclosed_affiliation"
    HOSTILE_STATE_LINK = "hostile_state_link"
    REGISTER_NOT_CONSULTED = "register_not_consulted"
    REGISTRATION_NUMBER_MISSING = "registration_number_missing"
    WEBSITE_NOT_REGISTERED = "website_not_registered"
    WEBSITE_REGISTERED_AFTER_START = "website_registered_after_start"
    WEBSITE_ACTIVE_IN_PERIOD = "website_active_in_period"
    WEBSITE_NO_ACTIVITY_IN_PERIOD = "website_no_activity_in_period"
    WEBSITE_RECORDS_UNAVAILABLE = "website_records_unavailable"


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


# The risk category a discrepancy becomes when it is drafted into a finding.
CHECK_CATEGORY: Mapping[CheckCode, str] = {
    CheckCode.ORGANISATION_NOT_FOUND: "identity",
    CheckCode.STARTED_BEFORE_REGISTRATION: "identity",
    CheckCode.ENDED_AFTER_DISSOLUTION: "identity",
    CheckCode.ROLE_NOT_ON_REGISTER: "identity",
    CheckCode.ROLE_PERIOD_DIFFERS: "identity",
    CheckCode.UNDISCLOSED_AFFILIATION: "undisclosed_interest",
    CheckCode.HOSTILE_STATE_LINK: "hostile_state",
    CheckCode.WEBSITE_NOT_REGISTERED: "identity",
    CheckCode.WEBSITE_REGISTERED_AFTER_START: "identity",
}
# What a website says about a claim is circumstantial: it never contradicts the claim the
# way a register does, so the connections graph does not mark the claim contradicted.
WEBSITE_CODES = frozenset(
    {
        CheckCode.WEBSITE_NOT_REGISTERED,
        CheckCode.WEBSITE_REGISTERED_AFTER_START,
        CheckCode.WEBSITE_ACTIVE_IN_PERIOD,
        CheckCode.WEBSITE_NO_ACTIVITY_IN_PERIOD,
        CheckCode.WEBSITE_RECORDS_UNAVAILABLE,
    }
)


@dataclass(frozen=True)
class Claim:
    key: str
    organisation: str
    country: str  # ISO 3166-1 alpha-2
    registration_number: str | None
    role: ClaimRole
    start: date
    end: date | None


@dataclass(frozen=True)
class OrgPerson:
    name: str
    role: ClaimRole
    appointed_on: date | None = None
    resigned_on: date | None = None


@dataclass(frozen=True)
class OrgFacts:
    """What one register says about one organisation."""

    register: str
    found: bool
    name: str | None = None
    identifier: str | None = None  # "UA-EDR:12345678", "GB-COH:01234567"
    registered_on: date | None = None
    dissolved_on: date | None = None
    status: str | None = None
    people: tuple[OrgPerson, ...] = ()
    recorded_roles: frozenset[ClaimRole] = frozenset()


@dataclass(frozen=True)
class Affiliation:
    """A role a register gives the candidate, resting on a match the analyst reviews."""

    match_key: str
    organisation: str
    identifier: str | None
    country: str
    role: ClaimRole


@dataclass(frozen=True)
class Check:
    outcome: CheckOutcome
    code: CheckCode
    severity: Severity | None
    claim_key: str | None = None
    match_key: str | None = None
    values: Mapping[str, str] = field(default_factory=dict)


def claim_identifier(claim: Claim) -> str | None:
    """The claim's register number in the "SCHEME:value" form the registers use."""
    if not claim.registration_number:
        return None
    if claim.country == "UA":
        code = normalize_edrpou(claim.registration_number)
        return f"UA-EDR:{code}" if code else None
    if claim.country == "GB":
        number = normalize_uk_company_number(claim.registration_number)
        return f"GB-COH:{number}" if number else None
    return None


def verify_claim(claim: Claim, facts: OrgFacts | None, subject: PersonQuery) -> list[Check]:
    """Compare one claim with the register's facts; None means no register covers it."""
    if facts is None:
        return [
            _check(
                CheckOutcome.NOT_VERIFIABLE,
                CheckCode.NO_REGISTER_FOR_COUNTRY,
                None,
                claim,
                country=claim.country,
            )
        ]
    if not facts.found:
        return [
            _check(
                CheckOutcome.DISCREPANCY,
                CheckCode.ORGANISATION_NOT_FOUND,
                Severity.MEDIUM,
                claim,
                register=facts.register,
                number=claim.registration_number or "",
            )
        ]
    checks = _date_checks(claim, facts)
    if claim.role in facts.recorded_roles:
        checks.extend(_role_checks(claim, facts, subject))
    else:
        checks.append(
            _check(
                CheckOutcome.NOT_VERIFIABLE,
                CheckCode.ROLE_NOT_RECORDED_BY_REGISTER,
                None,
                claim,
                register=facts.register,
                role=claim.role.value,
            )
        )
    return checks


def _date_checks(claim: Claim, facts: OrgFacts) -> list[Check]:
    checks: list[Check] = []
    if facts.registered_on and _month(claim.start) < _month(facts.registered_on):
        checks.append(
            _check(
                CheckOutcome.DISCREPANCY,
                CheckCode.STARTED_BEFORE_REGISTRATION,
                Severity.HIGH,
                claim,
                claimed_start=claim.start.isoformat(),
                registered_on=facts.registered_on.isoformat(),
            )
        )
    if facts.dissolved_on and claim.end and _month(claim.end) > _month(facts.dissolved_on):
        checks.append(
            _check(
                CheckOutcome.DISCREPANCY,
                CheckCode.ENDED_AFTER_DISSOLUTION,
                Severity.MEDIUM,
                claim,
                claimed_end=claim.end.isoformat(),
                dissolved_on=facts.dissolved_on.isoformat(),
            )
        )
    if not checks:
        registered = facts.registered_on.isoformat() if facts.registered_on else ""
        checks.append(
            _check(
                CheckOutcome.CONFIRMED,
                CheckCode.ORGANISATION_REGISTERED,
                None,
                claim,
                name=facts.name or claim.organisation,
                registered_on=registered,
            )
        )
    return checks


def _role_checks(claim: Claim, facts: OrgFacts, subject: PersonQuery) -> list[Check]:
    holders = [person for person in facts.people if person.role == claim.role]
    scored = [(match_person(subject, PersonRecord((person.name,))), person) for person in holders]
    found = [
        (assessment.score, person) for assessment, person in scored if assessment.band in _MATCHED
    ]
    if not found:
        return [
            _check(
                CheckOutcome.DISCREPANCY,
                CheckCode.ROLE_NOT_ON_REGISTER,
                Severity.HIGH,
                claim,
                role=claim.role.value,
                register=facts.register,
                listed=str(len(holders)),
            )
        ]
    person = max(found, key=lambda item: item[0])[1]
    checks = [
        _check(
            CheckOutcome.CONFIRMED,
            CheckCode.ROLE_ON_REGISTER,
            None,
            claim,
            role=claim.role.value,
            name=person.name,
        )
    ]
    if _period_differs(claim, person):
        checks.append(
            _check(
                CheckOutcome.DISCREPANCY,
                CheckCode.ROLE_PERIOD_DIFFERS,
                Severity.LOW,
                claim,
                claimed_start=claim.start.isoformat(),
                appointed_on=person.appointed_on.isoformat() if person.appointed_on else "",
                claimed_end=claim.end.isoformat() if claim.end else "",
                resigned_on=person.resigned_on.isoformat() if person.resigned_on else "",
            )
        )
    return checks


def _period_differs(claim: Claim, person: OrgPerson) -> bool:
    if person.appointed_on and abs((claim.start - person.appointed_on).days) > (
        ROLE_PERIOD_TOLERANCE_DAYS
    ):
        return True
    if claim.end and person.resigned_on:
        return abs((claim.end - person.resigned_on).days) > ROLE_PERIOD_TOLERANCE_DAYS
    return False


def undisclosed_affiliations(
    claims: Sequence[Claim], affiliations: Sequence[Affiliation]
) -> list[Check]:
    """Register roles the candidate did not declare. An ownership role is only covered by a
    declared ownership: shares in an employer are still an undeclared business interest."""
    checks: list[Check] = []
    for affiliation in affiliations:
        relevant = [
            c
            for c in claims
            if affiliation.role not in OWNERSHIP_ROLES or c.role in OWNERSHIP_ROLES
        ]
        if any(_same_organisation(claim, affiliation) for claim in relevant):
            continue
        checks.append(
            Check(
                CheckOutcome.DISCREPANCY,
                CheckCode.UNDISCLOSED_AFFILIATION,
                Severity.HIGH,
                match_key=affiliation.match_key,
                values={
                    "organisation": affiliation.organisation,
                    "role": affiliation.role.value,
                    "identifier": affiliation.identifier or "",
                },
            )
        )
    return checks


def _same_organisation(claim: Claim, affiliation: Affiliation) -> bool:
    identifier = claim_identifier(claim)
    if identifier and affiliation.identifier:
        return identifier == affiliation.identifier
    assessment = match_org(
        OrgRecord((claim.organisation,), countries=frozenset({claim.country})),
        OrgRecord((affiliation.organisation,), countries=frozenset({affiliation.country})),
    )
    return assessment.band in _MATCHED


def hostile_state_links(
    affiliation: Affiliation,
    co_owners: Sequence[tuple[str, str | None]],
    hostile_states: frozenset[str],
) -> list[Check]:
    """Co-owners of an affiliated organisation registered in a hostile state."""
    return [
        Check(
            CheckOutcome.DISCREPANCY,
            CheckCode.HOSTILE_STATE_LINK,
            Severity.HIGH,
            match_key=affiliation.match_key,
            values={"organisation": affiliation.organisation, "co_owner": name, "country": country},
        )
        for name, country in co_owners
        if country in hostile_states
    ]


def _month(day: date) -> tuple[int, int]:
    return day.year, day.month


def _check(
    outcome: CheckOutcome,
    code: CheckCode,
    severity: Severity | None,
    claim: Claim,
    **values: str,
) -> Check:
    return Check(outcome, code, severity, claim_key=claim.key, values=values)
