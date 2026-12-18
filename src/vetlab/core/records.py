"""Records as the bulk registers hold them: what the source parsers produce and the database
loads. They live here so that neither of those adapters depends on the other."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

PERSON_SCHEMAS = frozenset({"Person"})
ORGANISATION_SCHEMAS = frozenset({"Organization", "Company", "LegalEntity", "PublicBody"})
EDR_ACTIVE_STATUS = "зареєстровано"


class EntityKind(StrEnum):
    SANCTIONED = "sanctioned"
    PEP = "pep"
    OTHER = "other"  # wanted lists, debarments, regulatory actions


@dataclass(frozen=True)
class SanctionsEntity:
    entity_id: str
    schema: str
    kind: EntityKind
    name: str
    aliases: tuple[str, ...]
    birth_dates: tuple[str, ...]
    countries: tuple[str, ...]
    identifiers: tuple[str, ...]
    sanctions: tuple[str, ...]
    program_ids: tuple[str, ...]
    datasets: tuple[str, ...]
    first_seen: str
    last_seen: str
    last_change: str

    @property
    def is_person(self) -> bool:
        return self.schema in PERSON_SCHEMAS


class RoleKind(StrEnum):
    FOUNDER = "founder"
    BENEFICIARY = "beneficiary"
    SIGNER = "signer"
    MEMBER = "member"


@dataclass(frozen=True)
class EdrRole:
    kind: RoleKind
    name: str
    raw: str
    citizenship: str | None = None
    code: str | None = None  # the EDRPOU of a founder that is itself a legal entity
    share_uah: Decimal | None = None
    share_percent: Decimal | None = None
    position: str | None = None


@dataclass(frozen=True)
class EdrSubject:
    edrpou: str
    name: str
    short_name: str | None
    legal_form: str | None
    status: str | None
    registration: str | None
    registered_on: date | None
    capital_uah: Decimal | None
    executive_power: str | None
    beneficiary_absence: str | None
    roles: tuple[EdrRole, ...]

    @property
    def active(self) -> bool:
        return (self.status or "").strip().lower() == EDR_ACTIVE_STATUS
