"""The Internet Archive's Wayback Machine: an independent, dated copy of a page.

A screenshot taken by this program is evidence the employer made; a copy in the public
archive is evidence a third party holds, which the candidate cannot dispute as edited.
Saving needs Save Page Now 2 keys (free with an archive.org account) sent as
"Authorization: LOW key:secret"; a save is a job that finishes later, so the job id is
kept and its result fetched on a later run. Without keys only the newest existing copy is
looked up. Some sites block the archive, Instagram and X among them; that is recorded as
the job's error.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from vetlab.core.websites import ArchiveHistory
from vetlab.errors import SourceError
from vetlab.sources.http import Fetched, HttpSource

SOURCE = "wayback"
ARCHIVE_URL = "https://archive.org"
WEB_URL = "https://web.archive.org"
MIN_INTERVAL_S = 2.0


class _Closest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    available: bool = False
    url: str = ""
    timestamp: str = ""
    status: str = ""


class _Snapshots(BaseModel):
    model_config = ConfigDict(extra="ignore")
    closest: _Closest | None = None


class _Available(BaseModel):
    model_config = ConfigDict(extra="ignore")
    archived_snapshots: _Snapshots = Field(default_factory=_Snapshots)


class _Job(BaseModel):
    model_config = ConfigDict(extra="ignore")
    job_id: str | None = None
    message: str | None = None
    status: str | None = None


class _Status(BaseModel):
    model_config = ConfigDict(extra="ignore")
    status: Literal["pending", "success", "error"]
    timestamp: str | None = None
    original_url: str | None = None
    status_ext: str | None = None
    message: str | None = None


@dataclass(frozen=True)
class Archived:
    url: str
    archived_at: datetime


@dataclass(frozen=True)
class SaveStatus:
    state: Literal["pending", "success", "error"]
    archived: Archived | None
    message: str | None


def parse_timestamp(text: str) -> datetime | None:
    try:
        return datetime.strptime(text[:14], "%Y%m%d%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None


_ROWS = TypeAdapter(list[list[str]])
MAX_HISTORY_ROWS = 1000  # one a month is about 350 for a site from 1996


def snapshot_url(web_url: str, domain: str, day: date) -> str:
    """The archive's copy of a site's home page nearest a day; the archive redirects to the
    nearest capture it has."""
    return f"{web_url.rstrip('/')}/web/{day:%Y%m%d}/{domain}"


def calendar_url(web_url: str, domain: str) -> str:
    """Every archived page of a site, for the analyst to browse."""
    return f"{web_url.rstrip('/')}/web/*/{domain}/*"


class Wayback:
    source = SOURCE

    def __init__(
        self,
        http: HttpSource,
        *,
        can_save: bool,
        archive_url: str = ARCHIVE_URL,
        web_url: str = WEB_URL,
    ) -> None:
        self._http = http
        self.can_save = can_save
        self._archive_url = archive_url.rstrip("/")
        self._web_url = web_url.rstrip("/")

    def closest(self, url: str) -> tuple[Archived | None, Fetched]:
        fetched = self._http.get(f"{self._archive_url}/wayback/available", {"url": url})
        found = self._parse(_Available, fetched).archived_snapshots.closest
        if found is None or not found.available or not found.url:
            return None, fetched
        archived_at = parse_timestamp(found.timestamp)
        if archived_at is None:
            raise SourceError(SOURCE, f"{fetched.url} gave an unreadable timestamp")
        return Archived(found.url.replace("http://", "https://", 1), archived_at), fetched

    def history(self, domain: str) -> tuple[ArchiveHistory, Fetched]:
        """When the site's home page was captured, at most once a month, through the CDX
        server's index; only captures the site answered with 200 count."""
        fetched = self._http.get(
            f"{self._web_url}/cdx/search/cdx",
            {
                "url": domain,
                "output": "json",
                "fl": "timestamp,statuscode",
                "filter": "statuscode:200",
                "collapse": "timestamp:6",
                "limit": MAX_HISTORY_ROWS,
            },
        )
        if fetched.status == 404:
            raise SourceError(SOURCE, f"{fetched.url} answered HTTP 404")
        if not fetched.body.strip():
            return ArchiveHistory(0, None, None), fetched  # the server sends nothing at all
        try:
            rows = _ROWS.validate_python(fetched.json(SOURCE))
        except ValidationError as error:
            raise SourceError(SOURCE, f"{fetched.url} has an unexpected shape") from error
        days = sorted(
            parsed.date() for row in rows[1:] if row and (parsed := parse_timestamp(row[0]))
        )
        by_year = Counter(day.year for day in days)
        first, last = (days[0], days[-1]) if days else (None, None)
        return ArchiveHistory(len(days), first, last, dict(sorted(by_year.items()))), fetched

    def links(self, domain: str, history: ArchiveHistory) -> dict[str, str]:
        """Where to see the captures: the first, the last, and the calendar of all."""
        if not history.months:
            return {}
        links = {"calendar": calendar_url(self._web_url, domain)}
        for kind, day in (("first", history.first_on), ("last", history.last_on)):
            if day is not None:
                links[kind] = snapshot_url(self._web_url, domain, day)
        return links

    def save(self, url: str) -> str:
        """Start a Save Page Now job and return its id."""
        if not self.can_save:
            raise SourceError(SOURCE, "saving needs Save Page Now keys")
        fetched = self._http.post_form(
            f"{self._web_url}/save", {"url": url, "skip_first_archive": "1"}
        )
        job = self._parse(_Job, fetched)
        if not job.job_id:
            raise SourceError(SOURCE, f"refused to save {url}: {job.message or job.status}")
        return job.job_id

    def status(self, job_id: str) -> SaveStatus:
        if not job_id.replace("-", "").replace("_", "").isalnum():
            raise SourceError(SOURCE, f"{job_id!r} is not a job id")
        status = self._parse(_Status, self._http.get(f"{self._web_url}/save/status/{job_id}"))
        if status.status != "success":
            return SaveStatus(status.status, None, status.message or status.status_ext)
        archived_at = parse_timestamp(status.timestamp or "")
        if archived_at is None or not status.original_url:
            raise SourceError(SOURCE, f"job {job_id} finished without a timestamp or address")
        url = f"{self._web_url}/web/{status.timestamp}/{status.original_url}"
        return SaveStatus("success", Archived(url, archived_at), None)

    def _parse[M: BaseModel](self, model: type[M], fetched: Fetched) -> M:
        if fetched.status == 404:
            raise SourceError(SOURCE, f"{fetched.url} answered HTTP 404")
        try:
            return model.model_validate(fetched.json(SOURCE))
        except ValidationError as error:
            raise SourceError(
                SOURCE, f"{fetched.url} has an unexpected shape: {error.error_count()} problems"
            ) from error
