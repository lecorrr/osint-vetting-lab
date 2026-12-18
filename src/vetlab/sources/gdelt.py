"""GDELT DOC 2.0: worldwide online news, searched by phrase, no key.

The API searches the full text of the articles it has seen in the last three months and
returns their titles and addresses, not their text. A result therefore means GDELT found
the phrase in the article; the title alone often does not show it. GDELT asks for no more
than one request every five seconds and answers a malformed query with a plain-text
message instead of JSON.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from vetlab.errors import SourceError
from vetlab.sources.http import Fetched, HttpSource

SOURCE = "gdelt"
BASE_URL = "https://api.gdeltproject.org"
MIN_INTERVAL_S = 5.5
DOC_PATH = "/api/v2/doc/doc"
MAX_RECORDS = 250
_STAMP = "%Y%m%d%H%M%S"


class _Article(BaseModel):
    model_config = ConfigDict(extra="ignore")
    url: str
    title: str = ""
    seendate: str = ""
    domain: str = ""
    language: str = ""
    sourcecountry: str = ""


class _ArtList(BaseModel):
    model_config = ConfigDict(extra="ignore")
    articles: list[_Article] = Field(default_factory=list)


@dataclass(frozen=True)
class Article:
    url: str
    title: str
    seen_at: datetime | None
    domain: str
    language: str
    country: str


def parse_seendate(text: str) -> datetime | None:
    try:
        return datetime.strptime(text, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


class Gdelt:
    source = SOURCE

    def __init__(self, http: HttpSource) -> None:
        self._http = http

    def search(
        self, phrase: str, since: datetime, until: datetime
    ) -> tuple[list[Article], Fetched]:
        """Articles first seen between the two times that contain the phrase."""
        words = phrase.replace('"', " ").split()
        if len(words) < 2 or any(len(word) < 3 for word in words):
            raise SourceError(SOURCE, f"{phrase!r} is too short for a GDELT phrase search")
        fetched = self._http.get(
            DOC_PATH,
            {
                "query": '"' + " ".join(words) + '"',
                "mode": "ArtList",
                "format": "json",
                "sort": "DateDesc",
                "maxrecords": MAX_RECORDS,
                "startdatetime": since.astimezone(UTC).strftime(_STAMP),
                "enddatetime": until.astimezone(UTC).strftime(_STAMP),
            },
        )
        if fetched.status == 404:
            raise SourceError(SOURCE, f"{fetched.url} answered HTTP 404")
        if not fetched.body.lstrip().startswith(b"{"):
            message = fetched.body[:200].decode("utf-8", "replace").strip()
            raise SourceError(SOURCE, f"refused the query: {message}")
        try:
            result = _ArtList.model_validate(fetched.json(SOURCE))
        except ValidationError as error:
            raise SourceError(
                SOURCE, f"{fetched.url} has an unexpected shape: {error.error_count()} problems"
            ) from error
        articles = [
            Article(
                a.url,
                " ".join(a.title.split()),
                parse_seendate(a.seendate),
                a.domain,
                a.language,
                a.sourcecountry,
            )
            for a in result.articles
        ]
        return articles, fetched
