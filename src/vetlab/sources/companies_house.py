"""UK Companies House public data API: officer search, appointments, profiles, officers.

A free key from the developer hub; HTTP basic authentication with the key as the user name
and an empty password; at most 600 requests in five minutes. The register lists officers
(directors, secretaries, LLP members), not employees or shareholders, and gives officers'
birth dates as month and year only.
"""

import re
from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from vetlab.core.identifiers import normalize_uk_company_number
from vetlab.core.model import ClaimRole
from vetlab.errors import InvalidInputError, SourceError
from vetlab.sources.http import Fetched, HttpSource

SOURCE = "gb_companies_house"
BASE_URL = "https://api.company-information.service.gov.uk"
MIN_INTERVAL_S = 0.5  # 600 requests per 5 minutes
_APPOINTMENTS_PATH = re.compile(r"/officers/[A-Za-z0-9_-]{1,64}/appointments/?")
_DIRECTOR_ROLES = frozenset(
    {
        "director",
        "corporate-director",
        "nominee-director",
        "corporate-nominee-director",
        "llp-member",
        "llp-designated-member",
        "corporate-llp-member",
        "corporate-llp-designated-member",
        "managing-officer",
        "corporate-managing-officer",
    }
)


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class _BirthDate(_Model):
    month: int | None = None
    year: int | None = None


class _Links(_Model):
    self_link: str | None = Field(default=None, alias="self")


class _OfficerSearchItem(_Model):
    title: str
    date_of_birth: _BirthDate | None = None
    appointment_count: int | None = None
    address_snippet: str | None = None
    links: _Links = Field(default_factory=_Links)


class _OfficerSearch(_Model):
    items: list[_OfficerSearchItem] = Field(default_factory=list)


class _AppointedTo(_Model):
    company_name: str | None = None
    company_number: str | None = None
    company_status: str | None = None


class _Appointment(_Model):
    appointed_to: _AppointedTo = Field(default_factory=_AppointedTo)
    officer_role: str | None = None
    appointed_on: date | None = None
    resigned_on: date | None = None
    name: str | None = None
    nationality: str | None = None
    country_of_residence: str | None = None


class _AppointmentList(_Model):
    name: str | None = None
    date_of_birth: _BirthDate | None = None
    items: list[_Appointment] = Field(default_factory=list)


class _CompanyProfile(_Model):
    company_name: str
    company_number: str
    company_status: str | None = None
    date_of_creation: date | None = None
    date_of_cessation: date | None = None
    company_type: str | None = Field(default=None, alias="type")


class _CompanyOfficer(_Model):
    name: str
    officer_role: str | None = None
    appointed_on: date | None = None
    resigned_on: date | None = None
    date_of_birth: _BirthDate | None = None
    nationality: str | None = None


class _OfficerList(_Model):
    items: list[_CompanyOfficer] = Field(default_factory=list)


@dataclass(frozen=True)
class OfficerHit:
    name: str
    birth: str | None  # "YYYY-MM"
    appointments_path: str | None
    appointment_count: int | None
    address_snippet: str | None


@dataclass(frozen=True)
class Appointment:
    company_name: str
    company_number: str | None
    company_status: str | None
    role: str | None
    appointed_on: date | None
    resigned_on: date | None
    officer_name: str | None
    nationality: str | None


@dataclass(frozen=True)
class CompanyProfile:
    name: str
    number: str
    status: str | None
    created_on: date | None
    ceased_on: date | None
    company_type: str | None


@dataclass(frozen=True)
class CompanyOfficer:
    name: str
    role: str | None
    appointed_on: date | None
    resigned_on: date | None
    birth: str | None
    nationality: str | None


def claim_role(officer_role: str | None) -> ClaimRole | None:
    """The claim role an officer role counts as; secretaries count as none."""
    return ClaimRole.DIRECTOR if officer_role in _DIRECTOR_ROLES else None


class CompaniesHouse:
    source = SOURCE

    def __init__(self, http: HttpSource) -> None:
        self._http = http

    def search_officers(self, query: str, limit: int = 20) -> tuple[list[OfficerHit], Fetched]:
        fetched = self._http.get("/search/officers", {"q": query, "items_per_page": limit})
        result = self._parse(fetched, _OfficerSearch, empty_on_404=True)
        hits = [
            OfficerHit(
                item.title,
                _birth(item.date_of_birth),
                item.links.self_link,
                item.appointment_count,
                item.address_snippet,
            )
            for item in (result.items if result else [])
        ]
        return hits, fetched

    def appointments(self, path: str) -> tuple[list[Appointment], Fetched]:
        """An officer's appointments, from the link a search result gave."""
        if not _APPOINTMENTS_PATH.fullmatch(path):
            raise SourceError(self.source, f"unexpected appointments link {path!r}")
        fetched = self._http.get(path, {"items_per_page": 50})
        result = self._parse(fetched, _AppointmentList, empty_on_404=True)
        appointments = [
            Appointment(
                company_name=item.appointed_to.company_name or "",
                company_number=item.appointed_to.company_number,
                company_status=item.appointed_to.company_status,
                role=item.officer_role,
                appointed_on=item.appointed_on,
                resigned_on=item.resigned_on,
                officer_name=item.name or (result.name if result else None),
                nationality=item.nationality,
            )
            for item in (result.items if result else [])
        ]
        return appointments, fetched

    def company(self, number: str) -> tuple[CompanyProfile | None, Fetched]:
        fetched = self._http.get(f"/company/{_company_number(number)}")
        profile = self._parse(fetched, _CompanyProfile, empty_on_404=True)
        return (_profile(profile) if profile else None), fetched

    def officers(self, number: str) -> tuple[list[CompanyOfficer], Fetched]:
        fetched = self._http.get(
            f"/company/{_company_number(number)}/officers", {"items_per_page": 100}
        )
        result = self._parse(fetched, _OfficerList, empty_on_404=True)
        return (_officers(result) if result else []), fetched

    def _parse[M: BaseModel](
        self, fetched: Fetched, model: type[M], *, empty_on_404: bool
    ) -> M | None:
        if fetched.status == 404 and empty_on_404:
            return None
        try:
            return model.model_validate(fetched.json(self.source))
        except ValidationError as error:
            raise SourceError(
                self.source,
                f"{fetched.url} has an unexpected shape: {error.error_count()} problems",
            ) from error


def parse_profile(body: bytes) -> CompanyProfile:
    """A company profile as the API sent it, read back from stored evidence."""
    return _profile(_stored(body, _CompanyProfile))


def parse_officers(body: bytes) -> list[CompanyOfficer]:
    """A company's officer list as the API sent it, read back from stored evidence."""
    return _officers(_stored(body, _OfficerList))


def _stored[M: BaseModel](body: bytes, model: type[M]) -> M:
    try:
        return model.model_validate_json(body)
    except ValidationError as error:
        raise SourceError(SOURCE, "a stored response has an unexpected shape") from error


def _profile(profile: _CompanyProfile) -> CompanyProfile:
    return CompanyProfile(
        profile.company_name,
        profile.company_number,
        profile.company_status,
        profile.date_of_creation,
        profile.date_of_cessation,
        profile.company_type,
    )


def _officers(result: _OfficerList) -> list[CompanyOfficer]:
    return [
        CompanyOfficer(
            item.name,
            item.officer_role,
            item.appointed_on,
            item.resigned_on,
            _birth(item.date_of_birth),
            item.nationality,
        )
        for item in result.items
    ]


def _company_number(number: str) -> str:
    normalized = normalize_uk_company_number(number)
    if normalized is None:
        raise InvalidInputError(f"{number!r} is not a Companies House company number")
    return normalized


def _birth(value: _BirthDate | None) -> str | None:
    if value is None or value.year is None:
        return None
    return f"{value.year:04d}-{value.month:02d}" if value.month else f"{value.year:04d}"
