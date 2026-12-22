"""Types shared by the core modules and everything that calls them."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

type ReasonValue = str | int | float


class Band(StrEnum):
    """How likely a source record is about the person or organisation searched for."""

    STRONG = "strong"  # names agree and an identifier (birth date, register code) agrees
    POSSIBLE = "possible"  # names agree; nothing independent confirms it
    WEAK = "weak"  # names are close; worth a look, usually someone else
    NONE = "none"


class ReasonCode(StrEnum):
    SURNAME_SAME = "surname_same"
    SURNAME_SIMILAR = "surname_similar"
    SURNAME_DIFFERS = "surname_differs"
    GIVEN_NAME_EQUIVALENT = "given_name_equivalent"
    GIVEN_NAME_SAME = "given_name_same"
    GIVEN_NAME_INITIAL = "given_name_initial"
    GIVEN_NAME_SIMILAR = "given_name_similar"
    GIVEN_NAME_DIFFERS = "given_name_differs"
    PATRONYMIC_SAME = "patronymic_same"
    PATRONYMIC_DIFFERS = "patronymic_differs"
    PATRONYMIC_NOT_ON_RECORD = "patronymic_not_on_record"
    BIRTH_DATE_SAME = "birth_date_same"
    BIRTH_MONTH_SAME = "birth_month_same"
    BIRTH_YEAR_SAME = "birth_year_same"
    BIRTH_DATE_CONFLICT = "birth_date_conflict"
    BIRTH_DATE_UNKNOWN = "birth_date_unknown"
    COUNTRY_AGREES = "country_agrees"
    COUNTRY_DIFFERS = "country_differs"
    ORG_NAME_SAME = "org_name_same"
    ORG_NAME_SIMILAR = "org_name_similar"
    ORG_NAME_DIFFERS = "org_name_differs"
    IDENTIFIER_SAME = "identifier_same"
    IDENTIFIER_DIFFERS = "identifier_differs"
    SURNAME_ONLY_IN_CASE = "surname_only_in_case"
    KNOWN_ORG_IS_PARTY = "known_org_is_party"
    NAME_IN_TEXT = "name_in_text"
    SURNAME_AND_INITIAL_IN_TEXT = "surname_and_initial_in_text"
    KNOWN_ORG_IN_TEXT = "known_org_in_text"
    ORG_NAME_IN_TEXT = "org_name_in_text"
    FOUND_BY_SOURCE_SEARCH = "found_by_source_search"
    EMAIL_IN_BREACH = "email_in_breach"
    PROFILE_DECLARED = "profile_declared"
    USERNAME_DECLARED = "username_declared"
    USERNAME_FOUND = "username_found"
    ACCOUNT_HAS_NO_NAME = "account_has_no_name"


@dataclass(frozen=True)
class Reason:
    code: ReasonCode
    values: Mapping[str, ReasonValue] = field(default_factory=dict)


@dataclass(frozen=True)
class MatchAssessment:
    score: float
    band: Band
    reasons: tuple[Reason, ...]
    matched_name: str


@dataclass(frozen=True)
class PersonName:
    """A name in parts. Registers and lists write the parts in any order."""

    surname: str
    given: str
    patronymic: str | None = None

    def full(self) -> str:
        return " ".join(part for part in (self.surname, self.given, self.patronymic) if part)


@dataclass(frozen=True)
class PersonQuery:
    """The person being vetted, as the screening compares them with records."""

    names: tuple[PersonName, ...]  # the Ukrainian spelling first, then passport spellings
    birth_date: date | None
    citizenships: frozenset[str]  # ISO 3166-1 alpha-2


@dataclass(frozen=True)
class PersonRecord:
    """A person as a source describes them. Partial dates are "YYYY" or "YYYY-MM"."""

    names: tuple[str, ...]
    birth_dates: tuple[str, ...] = ()
    countries: frozenset[str] = frozenset()


@dataclass(frozen=True)
class OrgRecord:
    names: tuple[str, ...]
    identifiers: frozenset[str] = frozenset()
    countries: frozenset[str] = frozenset()


class ClaimRole(StrEnum):
    """What a candidate says they were at an organisation."""

    EMPLOYEE = "employee"
    DIRECTOR = "director"
    FOUNDER = "founder"
    BENEFICIAL_OWNER = "beneficial_owner"


OWNERSHIP_ROLES = frozenset({ClaimRole.FOUNDER, ClaimRole.BENEFICIAL_OWNER})
