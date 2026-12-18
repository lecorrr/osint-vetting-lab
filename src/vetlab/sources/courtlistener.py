"""CourtListener (Free Law Project) search API, version 4: United States case law.

A free token sent as "Authorization: Token <token>". The search looks for the candidate's
surname in case names: opinions name the parties, rarely with more than a surname for a
person, and never with a birth date, so a hit is a lead for the analyst, not a match.
"""

from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from vetlab.errors import SourceError
from vetlab.sources.http import Fetched, HttpSource

SOURCE = "us_courtlistener"
BASE_URL = "https://www.courtlistener.com"
MIN_INTERVAL_S = 1.0
SEARCH_PATH = "/api/rest/v4/search/"


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class _Hit(_Model):
    case_name: str = Field(default="", alias="caseName")
    court: str | None = None
    court_id: str | None = None
    date_filed: date | None = Field(default=None, alias="dateFiled")
    docket_number: str | None = Field(default=None, alias="docketNumber")
    absolute_url: str | None = None
    cluster_id: int | None = None


class _Search(_Model):
    count: int | None = None
    results: list[_Hit] = Field(default_factory=list)


@dataclass(frozen=True)
class CaseHit:
    case_name: str
    court: str | None
    date_filed: date | None
    docket_number: str | None
    url: str | None
    cluster_id: int | None


class CourtListener:
    source = SOURCE

    def __init__(self, http: HttpSource, base_url: str = BASE_URL) -> None:
        self._http = http
        self._base_url = base_url.rstrip("/")

    def search_case_names(self, surname: str) -> tuple[list[CaseHit], Fetched]:
        """Opinions whose case name contains the surname as a phrase."""
        phrase = surname.replace('"', " ").strip()
        if not phrase:
            raise SourceError(self.source, "an empty surname cannot be searched")
        fetched = self._http.get(SEARCH_PATH, {"q": f'caseName:("{phrase}")', "type": "o"})
        try:
            result = _Search.model_validate(fetched.json(self.source))
        except ValidationError as error:
            raise SourceError(
                self.source,
                f"{fetched.url} has an unexpected shape: {error.error_count()} problems",
            ) from error
        hits = [
            CaseHit(
                hit.case_name,
                hit.court,
                hit.date_filed,
                hit.docket_number,
                self._base_url + hit.absolute_url if hit.absolute_url else None,
                hit.cluster_id,
            )
            for hit in result.results
            if hit.case_name
        ]
        return hits, fetched
