from datetime import date

import pytest
from hypothesis import given
from hypothesis import strategies as st

from vetlab.core.accounts import (
    CHECKED,
    PLATFORMS,
    Account,
    assess_account,
    normalize_username,
    platform_of,
)
from vetlab.core.claims import Check, CheckCode, CheckOutcome, Claim, Severity
from vetlab.core.model import Band, ClaimRole, PersonName, PersonQuery, ReasonCode
from vetlab.core.websites import (
    ArchiveHistory,
    Certificates,
    Registration,
    WebsiteFacts,
    normalize_domain,
    registry_names,
    website_checks,
)
from vetlab.errors import InvalidInputError

QUERY = PersonQuery(
    (PersonName("Ліщинська", "Оксана", "Ігорівна"), PersonName("Lishchynska", "Oksana")),
    date(1991, 4, 12),
    frozenset({"UA"}),
)


# Usernames and platforms


@pytest.mark.parametrize(
    ("text", "expected"),
    [("olishchynska", "olishchynska"), (" @o.lish-91 ", "o.lish-91"), ("A_b", "A_b")],
)
def test_usernames_are_kept_as_written_without_a_leading_at(text: str, expected: str) -> None:
    assert normalize_username(text) == expected


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "empty"),
        ("@", "empty"),
        ("a" * 65, "at most 64"),
        ("o lish", "not a username"),
        ("олена", "not a username"),
        ("name/../x", "not a username"),
        ("..", "not a username"),
        ("-_.", "not a username"),
    ],
)
def test_text_that_is_not_a_username_is_refused(text: str, message: str) -> None:
    with pytest.raises(InvalidInputError, match=message):
        normalize_username(text)


@pytest.mark.parametrize(
    ("url", "platform", "username"),
    [
        ("https://github.com/olishchynska", "github", "olishchynska"),
        ("https://www.github.com/olishchynska/", "github", "olishchynska"),
        ("https://gitlab.com/vsavchyn", "gitlab", "vsavchyn"),
        ("https://bsky.app/profile/olishchynska.bsky.social", "bluesky", "olishchynska"),
        ("https://mastodon.social/@tostapchuk", "mastodon", "tostapchuk"),
        ("https://news.ycombinator.com/user?id=TOstapchuk", "hackernews", "TOstapchuk"),
        ("https://t.me/tostapchuk", "telegram", "tostapchuk"),
        ("https://twitter.com/tostapchuk", "x", "tostapchuk"),
        ("https://ua.linkedin.com/in/oksana-lishchynska", "linkedin", "oksana-lishchynska"),
        ("https://www.reddit.com/u/vsavchyn", "reddit", "vsavchyn"),
        ("https://dou.ua/users/vsavchyn/", "dou", "vsavchyn"),
    ],
)
def test_declared_profile_addresses_give_platform_and_username(
    url: str, platform: str, username: str
) -> None:
    found = platform_of(url)
    assert found is not None
    assert (found[0].id, found[1]) == (platform, username)


@pytest.mark.parametrize(
    "url",
    [
        "https://profiles.example/in/olishchynska",
        "https://github.com/olishchynska/a-repository",
        "https://www.facebook.com/profile.php?id=1000123",
        "https://bsky.app/profile/someone.example.com",
        "https://t.me/abc",  # shorter than Telegram allows
        "http://[::1",
        "not a url",
    ],
)
def test_other_addresses_give_no_username(url: str) -> None:
    assert platform_of(url) is None


def test_profile_addresses_escape_the_name_and_six_platforms_are_looked_up() -> None:
    assert PLATFORMS["github"].profile_url("a b") == "https://github.com/a%20b"
    assert [p.id for p in CHECKED] == [
        "github",
        "gitlab",
        "codeberg",
        "bluesky",
        "mastodon",
        "hackernews",
    ]
    assert not {"vk", "ok", "yandex"} & set(PLATFORMS)


def account(name: str | None) -> Account:
    return Account("github", "olishchynska", "https://github.com/olishchynska", name, None)


@pytest.mark.parametrize(
    ("name", "declared_username", "declared_profile", "band", "first_reason"),
    [
        ("Oksana Lishchynska", True, False, Band.STRONG, ReasonCode.USERNAME_DECLARED),
        ("Оксана Ліщинська", False, False, Band.POSSIBLE, ReasonCode.USERNAME_FOUND),
        (None, True, False, Band.POSSIBLE, ReasonCode.USERNAME_DECLARED),
        (None, False, False, Band.WEAK, ReasonCode.USERNAME_FOUND),
        ("Victor Lishchynskyi", True, False, Band.WEAK, ReasonCode.USERNAME_DECLARED),
        ("Victor Lishchynskyi", False, True, Band.STRONG, ReasonCode.PROFILE_DECLARED),
    ],
)
def test_how_far_an_account_is_the_candidates(
    name: str | None,
    declared_username: bool,
    declared_profile: bool,
    band: Band,
    first_reason: ReasonCode,
) -> None:
    assessment = assess_account(
        QUERY,
        account(name),
        declared_username=declared_username,
        declared_profile=declared_profile,
    )
    assert assessment.band is band
    assert assessment.reasons[0].code is first_reason
    codes = {reason.code for reason in assessment.reasons}
    assert (ReasonCode.ACCOUNT_HAS_NO_NAME in codes) is (name is None)
    assert ReasonCode.BIRTH_DATE_UNKNOWN not in codes
    assert assessment.matched_name == (name or "")


# Websites


@pytest.mark.parametrize(
    ("text", "domain"),
    [
        ("sivert-data.example", "sivert-data.example"),
        ("https://WWW.Sivert-Data.example:8443/about?x=1", "sivert-data.example"),
        ("sivert-data.example/about", "sivert-data.example"),
        ("sivert-data.example.", "sivert-data.example"),
        ("київ.укр", "xn--b1alf1j.xn--j1amh"),
    ],
)
def test_domains_are_read_as_registries_name_them(text: str, domain: str) -> None:
    assert normalize_domain(text) == domain


@pytest.mark.parametrize(
    "text",
    [
        "localhost",
        "",
        "http://",
        "bad_label.example",
        "-dash.example",
        "example.123",
        "a." * 130 + "ua",
        "a" * 64 + ".example",
        "http://[::1",
    ],
)
def test_text_that_is_not_a_domain_is_refused(text: str) -> None:
    with pytest.raises(InvalidInputError, match="not a"):
        normalize_domain(text)


@given(st.from_regex(r"[a-z][a-z0-9-]{0,20}[a-z0-9]\.(example|com|ua)", fullmatch=True))
def test_normalizing_a_domain_twice_changes_nothing(domain: str) -> None:
    assert normalize_domain(normalize_domain(domain)) == normalize_domain(domain)


def test_registries_are_asked_for_the_longest_name_first() -> None:
    assert registry_names("shop.example.com.ua") == [
        "shop.example.com.ua",
        "example.com.ua",
        "com.ua",
    ]
    assert registry_names("example.ua") == ["example.ua"]


def claim(start: date, end: date | None = None) -> Claim:
    return Claim("c1", "ТОВ «Дата Вектор»", "UA", None, ClaimRole.FOUNDER, start, end)


def facts(
    registered: date | None = date(2016, 4, 5),
    certificates: tuple[date, date] | None = (date(2017, 5, 10), date(2025, 5, 10)),
    archive: tuple[date, date] | None = (date(2016, 6, 15), date(2025, 10, 15)),
    *,
    found: bool = True,
) -> WebsiteFacts:
    return WebsiteFacts(
        "sivert-data.example",
        Registration(found, "sivert-data.example", registered) if registered or not found else None,
        Certificates(9, *certificates, (), ()) if certificates else None,
        ArchiveHistory(29, *archive, {2016: 2}) if archive else None,
    )


def codes(checks: list[Check]) -> list[tuple[CheckOutcome, CheckCode]]:
    return [(check.outcome, check.code) for check in checks]


def test_a_site_in_use_through_the_stated_period_confirms_it() -> None:
    checks = website_checks(claim(date(2018, 9, 1), date(2022, 2, 1)), facts(), date(2026, 12, 22))
    assert codes(checks) == [(CheckOutcome.CONFIRMED, CheckCode.WEBSITE_ACTIVE_IN_PERIOD)]
    assert checks[0].values["first_seen"] == "2016-06-15"
    assert checks[0].values["first_seen_by"] == "archive"
    assert checks[0].claim_key == "c1"


def test_a_registration_after_the_start_is_a_low_discrepancy_and_absence_proves_nothing() -> None:
    late = facts(
        date(2023, 3, 2),
        (date(2023, 3, 9), date(2025, 3, 9)),
        (date(2023, 5, 15), date(2025, 8, 15)),
    )
    checks = website_checks(claim(date(2017, 4, 1), date(2019, 1, 1)), late, date(2026, 12, 22))
    assert codes(checks) == [
        (CheckOutcome.DISCREPANCY, CheckCode.WEBSITE_REGISTERED_AFTER_START),
        (CheckOutcome.NOT_VERIFIABLE, CheckCode.WEBSITE_NO_ACTIVITY_IN_PERIOD),
    ]
    assert checks[0].severity is Severity.LOW
    assert checks[0].values == {
        "website": "sivert-data.example",
        "source": "rdap",
        "registered_on": "2023-03-02",
        "claimed_start": "2017-04-01",
    }


def test_a_registration_in_the_month_of_the_start_is_not_after_it() -> None:
    same_month = facts(date(2022, 5, 20), (date(2022, 6, 1), date(2025, 6, 1)), None)
    checks = website_checks(claim(date(2022, 5, 1)), same_month, date(2026, 12, 22))
    assert codes(checks) == [(CheckOutcome.CONFIRMED, CheckCode.WEBSITE_ACTIVE_IN_PERIOD)]
    assert checks[0].values["first_seen_by"] == "certificates"


def test_a_domain_no_registry_holds_and_records_never_read() -> None:
    gone = website_checks(claim(date(2020, 1, 1)), facts(None, found=False), date(2026, 12, 22))
    assert codes(gone) == [(CheckOutcome.DISCREPANCY, CheckCode.WEBSITE_NOT_REGISTERED)]
    unread = WebsiteFacts("sivert-data.example")
    assert codes(website_checks(claim(date(2020, 1, 1)), unread, date(2026, 12, 22))) == [
        (CheckOutcome.NOT_VERIFIABLE, CheckCode.WEBSITE_RECORDS_UNAVAILABLE)
    ]
    assert unread.first_seen is None
    assert unread.last_seen is None


def test_without_captures_or_certificates_the_period_cannot_be_checked() -> None:
    silent = facts(date(2010, 1, 1), None, None)
    checks = website_checks(claim(date(2020, 1, 1)), silent, date(2026, 12, 22))
    assert codes(checks) == [(CheckOutcome.NOT_VERIFIABLE, CheckCode.WEBSITE_NO_ACTIVITY_IN_PERIOD)]
    assert checks[0].values["first_seen"] == ""
