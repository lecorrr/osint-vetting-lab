"""The fictional world online: websites with registry, certificate and archive records,
accounts on the platforms the program looks up, and the analyst's scripted desk research.

Every domain ends in .example (RFC 2606), every account and certificate is invented, and
the answers below follow the real services' formats: RDAP (RFC 9083) with an IANA-style
bootstrap file (RFC 9224), crt.sh's JSON rows, the Wayback CDX server's JSON rows, and
the platforms' documented user lookups, including how each says "no such user".
"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime

REGISTRY_TLD = "example"
ISSUERS = ("Fictional Trust Services", "Synthetic Web Certificates")


@dataclass(frozen=True)
class Website:
    domain: str
    registered_on: date
    registrar: str
    certificates: tuple[date, ...]  # the day each certificate became valid
    archived: tuple[date, ...]  # one capture of the home page per listed month


@dataclass(frozen=True)
class OnlineAccount:
    platform: str
    username: str
    display_name: str | None
    created_on: date


@dataclass(frozen=True)
class FoundIdentifier:
    kind: str  # username or domain
    value: str
    note: str


@dataclass(frozen=True)
class LoggedSearch:
    """A search the demo's analyst runs by hand: a planned query picked by template and by
    a piece of its text, on one engine."""

    engine: str
    template: str
    contains: str
    relevant: bool
    note: str | None = None


@dataclass(frozen=True)
class DeskResearch:
    found: tuple[FoundIdentifier, ...] = ()
    searches: tuple[LoggedSearch, ...] = ()


@dataclass(frozen=True)
class Presence:
    websites: tuple[Website, ...]
    accounts: tuple[OnlineAccount, ...]
    research: Mapping[str, DeskResearch]

    def website(self, domain: str) -> Website | None:
        return next((site for site in self.websites if site.domain == domain.lower()), None)

    def account(
        self, platform: str, username: str, *, case_sensitive: bool
    ) -> OnlineAccount | None:
        def same(name: str) -> bool:
            return name == username if case_sensitive else name.lower() == username.lower()

        return next((a for a in self.accounts if a.platform == platform and same(a.username)), None)


def _months(first: date, last: date, step: int) -> tuple[date, ...]:
    """A capture on the 15th of every step-th month from first to last."""
    days = []
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        days.append(date(year, month, 15))
        month += step
        year, month = year + (month - 1) // 12, (month - 1) % 12 + 1
    return tuple(days)


def _yearly(first: date, last_year: int) -> tuple[date, ...]:
    return tuple(date(year, first.month, first.day) for year in range(first.year, last_year + 1))


def build_presence() -> Presence:
    names = "Вигадані Імена ТОВ"
    registrar = "Example Names Ltd"
    return Presence(
        websites=(
            Website(
                "sivert-data.example",
                date(2016, 4, 5),
                names,
                _yearly(date(2017, 5, 10), 2025),
                _months(date(2016, 6, 1), date(2025, 10, 1), 4),
            ),
            Website(
                "lishchyna-consult.example",
                date(2022, 5, 20),
                names,
                _yearly(date(2022, 6, 1), 2025),
                _months(date(2022, 7, 1), date(2025, 9, 1), 3),
            ),
            Website(
                "altair-eng.example",
                date(2014, 8, 11),
                names,
                _yearly(date(2016, 3, 2), 2025),
                _months(date(2015, 1, 1), date(2025, 8, 1), 6),
            ),
            Website(
                "borei-tech.example",
                date(2019, 10, 10),
                names,
                _yearly(date(2019, 11, 4), 2025),
                _months(date(2020, 2, 1), date(2025, 6, 1), 4),
            ),
            Website(
                "brightline-ledger.example",
                date(2011, 1, 17),
                registrar,
                _yearly(date(2016, 8, 20), 2019),
                _months(date(2012, 3, 1), date(2019, 11, 1), 5),
            ),
            Website(
                "datavector.example",
                date(2023, 3, 2),
                names,
                _yearly(date(2023, 3, 9), 2025),
                _months(date(2023, 5, 1), date(2025, 10, 1), 3),
            ),
            Website(
                "northgate-signals.example",
                date(2021, 6, 9),
                registrar,
                _yearly(date(2021, 7, 1), 2025),
                _months(date(2021, 8, 1), date(2025, 10, 1), 4),
            ),
        ),
        accounts=(
            OnlineAccount("github", "olishchynska", "Oksana Lishchynska", date(2015, 3, 2)),
            OnlineAccount("bluesky", "olishchynska", "Оксана Ліщинська", date(2023, 8, 14)),
            OnlineAccount("github", "tostapchuk", "Taras Ostapchuk", date(2012, 10, 21)),
            OnlineAccount("github", "vsavchyn", "Victor Savchyn", date(2011, 5, 3)),
            OnlineAccount("gitlab", "vsavchyn", "Veronika Savchyn", date(2016, 1, 12)),
        ),
        research={
            "lishchynska": DeskResearch(
                searches=(
                    LoggedSearch(
                        "google",
                        "name",
                        "Oksana Lishchynska",
                        relevant=True,
                        note="Стаття kharkiv-tech.example: виступ кандидатки на Kharkiv Data "
                        "Day від Lishchyna Consult; узгоджується з анкетою.",
                    ),
                    LoggedSearch("bing", "adverse_media_uk", "шахрайство", relevant=False),
                ),
            ),
            "ostapchuk": DeskResearch(
                found=(
                    FoundIdentifier(
                        "domain",
                        "borei-tech.example",
                        "Сайт ТОВ «Борей Техпостач», згаданий у статті kyiv-ledger.example.",
                    ),
                ),
                searches=(
                    LoggedSearch(
                        "google",
                        "name",
                        "Taras Ostapchuk",
                        relevant=True,
                        note="Дві різні особи: стаття kyiv-ledger.example про частку кандидата "
                        "в ТОВ «Борей Техпостач» і спортивна новина про футболіста-однофамільця "
                        "23 років. Сайт компанії додано до справи.",
                    ),
                    LoggedSearch("bing", "adverse_media_uk", "розшук", relevant=False),
                ),
            ),
            "savchyn": DeskResearch(
                searches=(
                    LoggedSearch(
                        "google",
                        "name_with_employer",
                        'Veronika Savchyn" "Brightline',
                        relevant=True,
                        note="Стаття ledger-weekly.example про мирову угоду з Brightline "
                        "Ledger Inc. щодо копіювання даних клієнтів; та сама справа, що в "
                        "судовому реєстрі.",
                    ),
                    LoggedSearch("brave", "adverse_media_en", "fraud", relevant=False),
                ),
            ),
        },
    )


# Answers in the services' own formats.


def rdap_bootstrap(service_url: str) -> dict[str, object]:
    return {
        "version": "1.0",
        "publication": "2026-12-01T00:00:00Z",
        "description": "Synthetic RDAP bootstrap file for the fictional world",
        "services": [[[REGISTRY_TLD], [service_url]]],
    }


def rdap_domain(presence: Presence, name: str) -> dict[str, object] | None:
    site = presence.website(name)
    if site is None:
        return None
    return {
        "rdapConformance": ["rdap_level_0"],
        "objectClassName": "domain",
        "handle": f"D{_digits(site.domain)}-EXAMPLE",
        "ldhName": site.domain.upper(),
        "status": ["client transfer prohibited"],
        "events": [
            {"eventAction": "registration", "eventDate": f"{site.registered_on}T09:00:00Z"},
            {"eventAction": "expiration", "eventDate": "2027-01-01T00:00:00Z"},
            {"eventAction": "last changed", "eventDate": "2026-01-02T00:00:00Z"},
        ],
        "entities": [
            {
                "objectClassName": "entity",
                "roles": ["registrar"],
                "vcardArray": [
                    "vcard",
                    [["version", {}, "text", "4.0"], ["fn", {}, "text", site.registrar]],
                ],
            }
        ],
        "nameservers": [
            {"objectClassName": "nameserver", "ldhName": "NS1.HOSTING.EXAMPLE"},
            {"objectClassName": "nameserver", "ldhName": "NS2.HOSTING.EXAMPLE"},
        ],
    }


def rdap_not_found() -> dict[str, object]:
    return {
        "errorCode": 404,
        "title": "Not Found",
        "description": ["The domain is not registered."],
    }


def crtsh_rows(presence: Presence, query: str) -> list[dict[str, object]]:
    """A certificate and its precertificate are two rows with one serial number, as on
    crt.sh."""
    site = presence.website(query.strip().removeprefix("%."))
    if site is None:
        return []
    return [
        _crtsh_row(site.domain, index, valid_from, copy)
        for index, valid_from in enumerate(site.certificates)
        for copy in range(2)
    ]


def _crtsh_row(domain: str, index: int, valid_from: date, copy: int) -> dict[str, object]:
    issuer = ISSUERS[index % len(ISSUERS)]
    serial = hashlib.sha256(f"{domain}{valid_from}".encode()).hexdigest()[:32]
    return {
        "issuer_ca_id": 1000 + index % len(ISSUERS),
        "issuer_name": f'C=UA, O="{issuer}", CN={issuer} R1',
        "common_name": domain,
        "name_value": f"{domain}\nwww.{domain}",
        "id": int(serial[:12], 16) * 2 + copy,
        "entry_timestamp": f"{valid_from}T10:00:00.000",
        "not_before": f"{valid_from}T09:00:00",
        "not_after": f"{date(valid_from.year + 1, valid_from.month, 1)}T09:00:00",
        "serial_number": serial,
        "result_count": 2,
    }


def cdx_rows(presence: Presence, url: str) -> list[list[str]]:
    site = presence.website(url.strip().split("/", 1)[0])
    if site is None:
        return []
    return [["timestamp", "statuscode"]] + [[f"{day:%Y%m%d}120000", "200"] for day in site.archived]


def github_user(presence: Presence, username: str) -> dict[str, object] | None:
    account = presence.account("github", username, case_sensitive=False)
    if account is None:
        return None
    return {
        "login": account.username,
        "id": _digits(account.username),
        "type": "User",
        "name": account.display_name,
        "html_url": f"https://github.com/{account.username}",
        "created_at": _stamp(account.created_on),
    }


def gitlab_users(presence: Presence, username: str) -> list[dict[str, object]]:
    account = presence.account("gitlab", username, case_sensitive=False)
    if account is None:
        return []
    return [
        {
            "id": _digits(account.username),
            "username": account.username,
            "name": account.display_name,
            "state": "active",
            "web_url": f"https://gitlab.com/{account.username}",
        }
    ]


def codeberg_user(presence: Presence, username: str) -> dict[str, object] | None:
    account = presence.account("codeberg", username, case_sensitive=False)
    if account is None:
        return None
    return {
        "id": _digits(account.username),
        "login": account.username,
        "full_name": account.display_name or "",
        "created": _stamp(account.created_on),
    }


def bluesky_profile(presence: Presence, actor: str) -> dict[str, object] | None:
    account = presence.account("bluesky", actor.removesuffix(".bsky.social"), case_sensitive=False)
    if account is None or not actor.endswith(".bsky.social"):
        return None
    return {
        "did": f"did:plc:{hashlib.sha256(actor.encode()).hexdigest()[:24]}",
        "handle": f"{account.username}.bsky.social",
        "displayName": account.display_name,
        "createdAt": _stamp(account.created_on),
    }


def mastodon_account(presence: Presence, acct: str) -> dict[str, object] | None:
    account = presence.account("mastodon", acct, case_sensitive=False)
    if account is None:
        return None
    return {
        "id": str(_digits(account.username)),
        "username": account.username,
        "acct": account.username,
        "display_name": account.display_name or "",
        "created_at": _stamp(account.created_on),
        "url": f"https://mastodon.social/@{account.username}",
    }


def hackernews_user(presence: Presence, username: str) -> dict[str, object] | None:
    account = presence.account("hackernews", username, case_sensitive=True)
    if account is None:
        return None
    created = datetime.combine(account.created_on, datetime.min.time(), UTC)
    return {"id": account.username, "created": int(created.timestamp()), "karma": 1}


def as_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode()


def _stamp(day: date) -> str:
    return f"{day}T08:00:00Z"


def _digits(text: str) -> int:
    return int(hashlib.sha256(text.encode()).hexdigest()[:8], 16)
