"""Online presence at screening: what public records say about the websites in a case, and
whether its usernames exist on the platforms that publish an interface for asking.

Websites: the registry (RDAP), the certificate transparency logs (crt.sh) and the Internet
Archive's capture index each answer for every website in the case. What they said is kept
per screening, and each stated employer's website is compared with the stated period.

Usernames: each platform is asked about each username through its documented interface.
An account that exists becomes a match for the analyst to confirm or reject, since anyone
may have taken the same name; a name that does not exist is recorded too, so the report
can say it was looked for. A platform whose rules do not allow the name is not asked.
"""

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from vetlab.core.accounts import CHECKED, PLATFORMS, assess_account, platform_of
from vetlab.core.claims import Check
from vetlab.core.model import PersonQuery
from vetlab.core.websites import (
    ArchiveHistory,
    Certificates,
    Registration,
    WebsiteFacts,
    website_checks,
)
from vetlab.db.tables import Claim, Identifier, WebsiteRecord
from vetlab.errors import SourceError
from vetlab.services.recording import Recorder, jsonable
from vetlab.services.verification import core_claim
from vetlab.sources import crtsh, rdap, wayback
from vetlab.sources.accounts import AccountSource
from vetlab.sources.crtsh import CrtSh
from vetlab.sources.rdap import Rdap
from vetlab.sources.wayback import Wayback

RDAP = rdap.SOURCE
CRTSH = crtsh.SOURCE
WAYBACK = wayback.SOURCE
WEBSITE_SOURCES = (RDAP, CRTSH, WAYBACK)
ACCOUNT_SOURCES = tuple(platform.id for platform in CHECKED)
PRESENCE_SOURCES = WEBSITE_SOURCES + ACCOUNT_SOURCES


@dataclass(frozen=True)
class PresenceTools:
    rdap: Rdap | None = None
    crtsh: CrtSh | None = None
    wayback: Wayback | None = None
    accounts: Mapping[str, AccountSource] = field(default_factory=dict)


@dataclass
class _Site:
    identifier: Identifier
    registration: Registration | None = None
    registration_evidence: uuid.UUID | None = None
    certificates: Certificates | None = None
    certificates_evidence: uuid.UUID | None = None
    archive: ArchiveHistory | None = None
    archive_evidence: uuid.UUID | None = None
    archive_links: dict[str, str] = field(default_factory=dict)

    @property
    def domain(self) -> str:
        return self.identifier.value

    def facts(self) -> WebsiteFacts:
        return WebsiteFacts(self.domain, self.registration, self.certificates, self.archive)

    def evidence_for(self, check: Check) -> uuid.UUID | None:
        """The record a check rests on: the registry's for a registration date, otherwise
        the record that saw the site first."""
        if check.values.get("source") == RDAP:
            return self.registration_evidence
        if check.values.get("first_seen_by") == "certificates":
            return self.certificates_evidence
        return self.archive_evidence or self.certificates_evidence


@dataclass
class PresenceRun:
    """The presence part of one screening run; the run calls a step per source."""

    session: Session
    recorder: Recorder
    tools: PresenceTools
    identifiers: Sequence[Identifier]
    query: PersonQuery
    declared_profiles: Sequence[str]
    lookups: dict[str, list[dict[str, str]]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._sites = [_Site(item) for item in self.identifiers if item.kind == "domain"]
        self._usernames = [item for item in self.identifiers if item.kind == "username"]
        self._profiles = {
            (platform.id, _key(platform.id, username))
            for platform, username in filter(None, map(platform_of, self.declared_profiles))
        }

    def unavailable(self, source: str) -> str | None:
        if source in WEBSITE_SOURCES:
            if self._website_tool(source) is None:
                return "not_configured"
            return None if self._sites else "no_websites"
        if source not in self.tools.accounts:
            return "not_configured"
        return None if self._usernames else "no_usernames"

    def step(self, source: str) -> Callable[[], int]:
        steps: dict[str, Callable[[], int]] = {
            RDAP: self._registrations,
            CRTSH: self._certificates,
            WAYBACK: self._archive,
        }
        return steps.get(source) or (lambda: self._accounts(source))

    def _website_tool(self, source: str) -> Rdap | CrtSh | Wayback | None:
        return {RDAP: self.tools.rdap, CRTSH: self.tools.crtsh, WAYBACK: self.tools.wayback}[source]

    # Each step collects its results first and stores them on the sites only at the end,
    # so a source that fails halfway leaves nothing that points at rolled-back evidence.

    def _registrations(self) -> int:
        registry = _required(self.tools.rdap, RDAP)
        results: list[tuple[_Site, Registration, uuid.UUID]] = []
        for site in self._sites:
            looked = registry.lookup(site.domain)
            if looked is None:  # no RDAP service for the top-level domain
                continue
            registration, fetched = looked
            evidence = self.recorder.api_evidence(RDAP, fetched, "Domain registry record")
            results.append((site, registration, evidence))
        for site, registration, evidence in results:
            site.registration, site.registration_evidence = registration, evidence
        return sum(registration.found for _, registration, _ in results)

    def _certificates(self) -> int:
        logs = _required(self.tools.crtsh, CRTSH)
        results: list[tuple[_Site, Certificates, uuid.UUID]] = []
        for site in self._sites:
            certificates, fetched = logs.search(site.domain)
            evidence = self.recorder.api_evidence(CRTSH, fetched, "Certificate transparency search")
            results.append((site, certificates, evidence))
        for site, certificates, evidence in results:
            site.certificates, site.certificates_evidence = certificates, evidence
        return sum(certificates.count > 0 for _, certificates, _ in results)

    def _archive(self) -> int:
        archive = _required(self.tools.wayback, WAYBACK)
        results: list[tuple[_Site, ArchiveHistory, uuid.UUID]] = []
        for site in self._sites:
            history, fetched = archive.history(site.domain)
            evidence = self.recorder.api_evidence(WAYBACK, fetched, "Archive capture index")
            results.append((site, history, evidence))
        for site, history, evidence in results:
            site.archive, site.archive_evidence = history, evidence
            site.archive_links = archive.links(site.domain, history)
        return sum(history.months > 0 for _, history, _ in results)

    def _accounts(self, source: str) -> int:
        lookup = _required(self.tools.accounts.get(source), source)
        platform = PLATFORMS[source]
        found = 0
        lookups: list[dict[str, str]] = []
        for identifier in self._usernames:
            username = identifier.value
            if not platform.allows(username):
                lookups.append({"username": username, "result": "not_applicable"})
                continue
            result = lookup.lookup(username)
            evidence = self.recorder.api_evidence(source, result.fetched, "Account lookup")
            account = result.account
            lookups.append(
                {
                    "username": username,
                    "result": "not_found" if account is None else "found",
                    "evidence_id": str(evidence),
                }
            )
            if account is None:
                continue
            assessment = assess_account(
                self.query,
                account,
                declared_username=identifier.origin == "declared",
                declared_profile=(source, _key(source, account.username)) in self._profiles,
            )
            self.recorder.match(
                source=source,
                target="account",
                record_ref=f"{source}:{_key(source, account.username)}",
                record=asdict(account) | {"looked_up_as": username},
                assessment=assessment,
                evidence_id=evidence,
            )
            found += 1
        self.lookups[source] = lookups
        return found

    def finish(self, attempted: set[str], claims: Sequence[Claim], today: date) -> None:
        """Keep what the records said about each website and compare each stated
        employer's website with the stated period. Nothing is written when no website
        source was tried, so a consent without websites leaves no trace of them."""
        if not self._sites or not attempted.intersection(WEBSITE_SOURCES):
            return
        for site in self._sites:
            self.session.add(
                WebsiteRecord(
                    id=uuid.uuid4(),
                    case_id=self.recorder.case_id,
                    screening_id=self.recorder.screening_id,
                    identifier_id=site.identifier.id,
                    domain=site.domain,
                    registration=_json(site.registration),
                    registration_evidence_id=site.registration_evidence,
                    certificates=_json(site.certificates),
                    certificates_evidence_id=site.certificates_evidence,
                    archive=_json(site.archive, links=site.archive_links),
                    archive_evidence_id=site.archive_evidence,
                )
            )
        sites = {site.domain: site for site in self._sites}
        for claim in claims:
            employer = sites.get(claim.website or "")
            if employer is None:
                continue
            for check in website_checks(core_claim(claim), employer.facts(), today):
                evidence = employer.evidence_for(check)
                self.recorder.check(check, claim_id=claim.id, evidence_id=evidence)


def _key(platform: str, username: str) -> str:
    return username if PLATFORMS[platform].case_sensitive else username.lower()


def _json(
    value: Registration | Certificates | ArchiveHistory | None, **extra: object
) -> dict[str, Any] | None:
    return None if value is None else dict(jsonable(asdict(value) | extra))


def _required[T](tool: T | None, source: str) -> T:
    if tool is None:
        raise SourceError(source, "not configured")
    return tool


@dataclass(frozen=True)
class ArchiveLink:
    kind: str  # calendar, first or last
    url: str


@dataclass(frozen=True)
class WebsiteView:
    """A website as the last screening found it, with links into the archive."""

    domain: str
    origin: str
    note: str | None
    organisations: tuple[str, ...]  # stated employers whose website it is
    record: WebsiteRecord
    archive_links: tuple[ArchiveLink, ...]


def website_views(
    session: Session, case_id: uuid.UUID, screening_id: uuid.UUID
) -> list[WebsiteView]:
    rows = session.execute(
        select(WebsiteRecord, Identifier)
        .join(Identifier, Identifier.id == WebsiteRecord.identifier_id)
        .where(WebsiteRecord.screening_id == screening_id)
        .order_by(Identifier.origin, WebsiteRecord.domain)
    ).all()
    claims = session.scalars(
        select(Claim).where(Claim.case_id == case_id).order_by(Claim.start_date)
    ).all()
    return [
        WebsiteView(
            record.domain,
            identifier.origin,
            identifier.note,
            tuple(claim.organisation for claim in claims if claim.website == record.domain),
            record,
            _archive_links(record),
        )
        for record, identifier in rows
    ]


def _archive_links(record: WebsiteRecord) -> tuple[ArchiveLink, ...]:
    links = (record.archive or {}).get("links")
    if not isinstance(links, dict):
        return ()
    return tuple(
        ArchiveLink(kind, str(links[kind]))
        for kind in ("first", "last", "calendar")
        if kind in links
    )
