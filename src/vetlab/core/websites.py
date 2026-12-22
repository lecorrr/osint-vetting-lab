"""What the public record says about a website, and what that says about a stated job.

Three independent records describe a domain: its registry (RDAP gives when it was
registered and by which registrar), certificate transparency logs (when certificates were
issued for it, and for which names) and the Internet Archive (when its pages were
captured). None is complete. A domain can be re-registered, so the registry's date may be
the latest registration, not the first. Certificates were rarely logged before 2018 and
small sites often had none before free certificates arrived in 2016. The archive captures
what it happens to find. So these records can confirm that a site was in use, and a
registration after the stated start is worth a question, but the absence of a capture or
a certificate proves nothing.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urlsplit

from vetlab.core.claims import Check, CheckCode, CheckOutcome, Claim, Severity
from vetlab.errors import InvalidInputError

MAX_DOMAIN_LENGTH = 253
MAX_NAMES = 50  # names seen in certificates kept per domain
_LABEL = re.compile(r"(?!-)[a-z0-9-]{1,63}(?<!-)")


def normalize_domain(text: str) -> str:
    """A website's domain as registries name it: lower case, international names in their
    ASCII form, without scheme, path, port, "www." or a trailing dot."""
    raw = text.strip()
    try:
        host = (urlsplit(raw).hostname or "") if "://" in raw else raw.split("/", 1)[0]
    except ValueError as error:
        raise InvalidInputError(f"{text!r} is not a website address") from error
    host = host.split(":", 1)[0].rstrip(".").lower().removeprefix("www.")
    try:
        ascii_host = host.encode("idna").decode("ascii")
    except UnicodeError as error:
        raise InvalidInputError(f"{text!r} is not a domain name") from error
    labels = ascii_host.split(".")
    valid = (
        len(labels) >= 2
        and all(_LABEL.fullmatch(label) for label in labels)
        and not labels[-1].isdigit()
        and len(ascii_host) <= MAX_DOMAIN_LENGTH
    )
    if not valid:
        raise InvalidInputError(f"{text!r} is not a domain name")
    return ascii_host


def registry_names(domain: str) -> list[str]:
    """The names to ask a registry for, longest first: "shop.example.com.ua" may be a name
    under the registered "example.com.ua". At most three, never a single label."""
    labels = domain.split(".")
    return [".".join(labels[start:]) for start in range(len(labels) - 1)][:3]


@dataclass(frozen=True)
class Registration:
    found: bool
    domain: str  # as the registry names it
    registered_on: date | None = None
    expires_on: date | None = None
    changed_on: date | None = None
    registrar: str | None = None
    statuses: tuple[str, ...] = ()
    nameservers: tuple[str, ...] = ()


@dataclass(frozen=True)
class Certificates:
    count: int
    first_issued_on: date | None
    last_issued_on: date | None
    names: tuple[str, ...]  # names the certificates were issued for, sorted
    issuers: tuple[str, ...]


@dataclass(frozen=True)
class ArchiveHistory:
    """Captures of the site's home page, counted in months: the history keeps one a month."""

    months: int
    first_on: date | None
    last_on: date | None
    by_year: Mapping[int, int] = field(default_factory=dict)  # months captured each year


@dataclass(frozen=True)
class Seen:
    on: date
    by: str  # "archive" or "certificates"


@dataclass(frozen=True)
class WebsiteFacts:
    """Each record is None when it could not be consulted."""

    domain: str
    registration: Registration | None = None
    certificates: Certificates | None = None
    archive: ArchiveHistory | None = None

    @property
    def first_seen(self) -> Seen | None:
        seen = [
            Seen(day, by)
            for day, by in (
                (self.archive.first_on if self.archive else None, "archive"),
                (self.certificates.first_issued_on if self.certificates else None, "certificates"),
            )
            if day is not None
        ]
        return min(seen, key=lambda item: item.on) if seen else None

    @property
    def last_seen(self) -> Seen | None:
        seen = [
            Seen(day, by)
            for day, by in (
                (self.archive.last_on if self.archive else None, "archive"),
                (self.certificates.last_issued_on if self.certificates else None, "certificates"),
            )
            if day is not None
        ]
        return max(seen, key=lambda item: item.on) if seen else None


def website_checks(claim: Claim, facts: WebsiteFacts, today: date) -> list[Check]:
    """Compare an employer's website, as the candidate gave it, with the stated period."""
    values = {"website": facts.domain}
    registration = facts.registration
    if registration is None and facts.certificates is None and facts.archive is None:
        return [
            _check(
                CheckOutcome.NOT_VERIFIABLE, CheckCode.WEBSITE_RECORDS_UNAVAILABLE, claim, values
            )
        ]
    if registration is not None and not registration.found:
        return [
            _check(
                CheckOutcome.DISCREPANCY,
                CheckCode.WEBSITE_NOT_REGISTERED,
                claim,
                values | {"source": "rdap"},
                Severity.LOW,
            )
        ]
    checks: list[Check] = []
    registered = registration.registered_on if registration else None
    if registered is not None and _month(registered) > _month(claim.start):
        checks.append(
            _check(
                CheckOutcome.DISCREPANCY,
                CheckCode.WEBSITE_REGISTERED_AFTER_START,
                claim,
                values
                | {
                    "source": "rdap",
                    "registered_on": registered.isoformat(),
                    "claimed_start": claim.start.isoformat(),
                },
                Severity.LOW,
            )
        )
    first, last = facts.first_seen, facts.last_seen
    end = claim.end or today
    if first is not None and last is not None and first.on <= end and last.on >= claim.start:
        checks.append(
            _check(
                CheckOutcome.CONFIRMED,
                CheckCode.WEBSITE_ACTIVE_IN_PERIOD,
                claim,
                values
                | {
                    "first_seen": first.on.isoformat(),
                    "first_seen_by": first.by,
                    "last_seen": last.on.isoformat(),
                    "last_seen_by": last.by,
                },
            )
        )
    else:
        seen = {
            "first_seen": first.on.isoformat() if first else "",
            "last_seen": last.on.isoformat() if last else "",
        }
        checks.append(
            _check(
                CheckOutcome.NOT_VERIFIABLE,
                CheckCode.WEBSITE_NO_ACTIVITY_IN_PERIOD,
                claim,
                values | seen,
            )
        )
    return checks


def _check(
    outcome: CheckOutcome,
    code: CheckCode,
    claim: Claim,
    values: Mapping[str, str],
    severity: Severity | None = None,
) -> Check:
    return Check(outcome, code, severity, claim_key=claim.key, values=dict(values))


def _month(day: date) -> tuple[int, int]:
    return day.year, day.month
