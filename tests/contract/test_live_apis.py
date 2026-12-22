"""The adapters against the real services: Companies House, CourtListener, GDELT, Have I
Been Pwned, Telegram's channel preview, the Wayback Machine, an image download, RDAP,
crt.sh, the Wayback CDX index and the platforms' user lookups.

Run with `make contract` and the keys in .env. These query public records only: a long-
dissolved company's profile, a landmark case, an institution's name in the news, an
official channel, a government home page, HIBP's own test account, Wikimedia Commons'
example image, the IANA-reserved example.com, the platforms' own accounts and names no
one holds, never a person, so no personal data is sent anywhere. They check that the
real responses still have the shapes the synthetic server imitates, and that a download
over HTTPS works through the egress proxy's tunnel.
"""

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from vetlab.imaging.inspect import inspect_image
from vetlab.sources import (
    accounts,
    companies_house,
    courtlistener,
    crtsh,
    gdelt,
    hibp,
    rdap,
    telegram,
    wayback,
)
from vetlab.sources.http import HttpSource
from vetlab.sources.images import ImageDownloader
from vetlab.sources.netguard import UrlGuard

HIBP_TEST_KEY = "0" * 32  # HIBP's published key for its test accounts; not a secret

pytestmark = pytest.mark.contract


def key(name: str) -> str:
    value = os.environ.get(name, "")
    if value:
        return value
    if os.environ.get("CONTRACT"):
        pytest.fail(f"{name} is needed for the contract tests")
    pytest.skip(f"set {name} to check the real API")


@pytest.fixture
def house() -> Iterator[companies_house.CompaniesHouse]:
    auth = httpx.BasicAuth(key("VETLAB_COMPANIES_HOUSE_API_KEY"), "")
    with httpx.Client(base_url=companies_house.BASE_URL, auth=auth, timeout=20) as client:
        yield companies_house.CompaniesHouse(
            HttpSource(
                client, source=companies_house.SOURCE, min_interval_s=companies_house.MIN_INTERVAL_S
            )
        )


def test_a_company_profile_and_its_officers_parse(house: companies_house.CompaniesHouse) -> None:
    profile, _ = house.company("00000006")
    assert profile is not None
    assert profile.number == "00000006"
    assert profile.created_on is not None
    officers, fetched = house.officers("00000006")
    assert fetched.status in (200, 404)
    assert isinstance(officers, list)


def test_a_case_name_search_parses() -> None:
    token = key("VETLAB_COURTLISTENER_TOKEN")
    headers = {"Authorization": f"Token {token}"}
    with httpx.Client(base_url=courtlistener.BASE_URL, headers=headers, timeout=20) as client:
        courts = courtlistener.CourtListener(
            HttpSource(
                client, source=courtlistener.SOURCE, min_interval_s=courtlistener.MIN_INTERVAL_S
            )
        )
        hits, _ = courts.search_case_names("Marbury")
    assert any("Madison" in hit.case_name for hit in hits)
    assert all(hit.url is None or hit.url.startswith("https://") for hit in hits)


_OPEN: list[httpx.Client] = []


@pytest.fixture(autouse=True)
def _close_clients() -> Iterator[None]:
    yield
    while _OPEN:
        _OPEN.pop().close()


def source(name: str, base_url: str = "", headers: dict[str, str] | None = None) -> HttpSource:
    client = httpx.Client(base_url=base_url, headers=headers or {}, timeout=30)
    _OPEN.append(client)
    return HttpSource(client, source=name, min_interval_s=6)


def test_hibp_s_test_account_parses() -> None:
    checker = hibp.Hibp(source(hibp.SOURCE, hibp.BASE_URL, {"hibp-api-key": HIBP_TEST_KEY}))
    breaches, _ = checker.breaches("multiple-breaches@hibp-integration-tests.com")
    assert len(breaches) > 1
    assert all(b.name and b.data_classes for b in breaches)
    single, _ = checker.breaches("account-exists@hibp-integration-tests.com")
    assert [b.name for b in single] == ["Adobe"]


def test_a_gdelt_phrase_search_parses() -> None:
    until = datetime.now(UTC)
    articles, _ = gdelt.Gdelt(source(gdelt.SOURCE, gdelt.BASE_URL)).search(
        "European Commission", until - timedelta(days=7), until
    )
    assert articles
    assert all(a.url.startswith("http") and a.seen_at is not None for a in articles)


def test_a_public_channel_preview_parses() -> None:
    preview = telegram.TelegramPreview(source(telegram.SOURCE, telegram.BASE_URL))
    posts, fetched = preview.search("telegram", "Telegram")
    assert fetched.status == 200
    assert posts
    assert all(p.post_id.startswith("telegram/") and p.text for p in posts)


def test_the_archive_s_newest_copy_parses() -> None:
    archive = wayback.Wayback(source(wayback.SOURCE), can_save=False)
    closest, _ = archive.closest("https://www.gov.uk/")
    assert closest is not None
    assert closest.url.startswith("https://web.archive.org/web/")


def test_a_public_image_downloads_over_https_through_the_egress_guard() -> None:
    url = "https://upload.wikimedia.org/wikipedia/commons/a/a9/Example.jpg"
    got = ImageDownloader(UrlGuard(), timeout_s=30).download(url)
    assert got.media_type == "image/jpeg"
    report = inspect_image(got.data)
    assert report.facts.format == "JPEG"
    assert report.preview_png.startswith(b"\x89PNG")


UNHELD = "vetlab-contract-no-such-name-2026"


def test_the_registry_record_of_a_reserved_domain_parses() -> None:
    registry = rdap.Rdap(source(rdap.SOURCE))
    looked = registry.lookup("example.com")
    assert looked is not None
    assert looked[0].found
    assert looked[0].registered_on is not None
    missing = registry.lookup(f"{UNHELD}.com")
    assert missing is not None
    assert missing[0].found is False


def test_certificates_of_a_reserved_domain_parse() -> None:
    certificates, _ = crtsh.CrtSh(source(crtsh.SOURCE, crtsh.BASE_URL)).search("example.com")
    assert certificates.count > 0
    assert certificates.first_issued_on is not None


def test_the_capture_history_of_a_reserved_domain_parses() -> None:
    archive = wayback.Wayback(source(wayback.SOURCE), can_save=False)
    history, _ = archive.history("example.com")
    assert history.months > 0
    assert history.first_on is not None


@pytest.mark.parametrize(
    ("kind", "base_url", "username"),
    [
        (accounts.GitHub, accounts.GITHUB_URL, "octocat"),
        (accounts.Mastodon, accounts.MASTODON_URL, "Mastodon"),
        (accounts.Codeberg, accounts.CODEBERG_URL, "Codeberg"),
    ],
)
def test_a_platform_s_own_account_parses(
    kind: type[accounts.PlatformSource], base_url: str, username: str
) -> None:
    found = kind(source(kind.platform, base_url)).lookup(username)
    assert found.account is not None
    assert found.account.username.lower() == username.lower()


@pytest.mark.parametrize(
    ("kind", "base_url"),
    [
        (accounts.GitHub, accounts.GITHUB_URL),
        (accounts.GitLab, accounts.GITLAB_URL),
        (accounts.Codeberg, accounts.CODEBERG_URL),
        (accounts.Bluesky, accounts.BLUESKY_URL),
        (accounts.Mastodon, accounts.MASTODON_URL),
        (accounts.HackerNews, accounts.HACKERNEWS_URL),
    ],
)
def test_a_name_no_one_holds_is_reported_as_not_found(
    kind: type[accounts.PlatformSource], base_url: str
) -> None:
    username = UNHELD[:15] if kind is accounts.HackerNews else UNHELD[:18]
    assert kind(source(kind.platform, base_url)).lookup(username).account is None
