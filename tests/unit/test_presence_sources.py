from collections.abc import Callable, Iterator
from datetime import date

import httpx
import pytest

from vetlab.core.websites import ArchiveHistory
from vetlab.errors import SourceError
from vetlab.sources import accounts, crtsh, rdap, wayback
from vetlab.sources.http import HttpSource
from vetlab.synthetic.server import RunningServer, serve_in_background
from vetlab.synthetic.world import build_world

_OPEN: list[httpx.Client] = []
Answer = Callable[[httpx.Request], httpx.Response]


@pytest.fixture(autouse=True)
def _close_clients() -> Iterator[None]:
    yield
    while _OPEN:
        _OPEN.pop().close()


@pytest.fixture(scope="module")
def server() -> Iterator[RunningServer]:
    with serve_in_background(build_world()) as running:
        yield running


def http(base_url: str = "") -> HttpSource:
    client = httpx.Client(base_url=base_url, timeout=30)
    _OPEN.append(client)
    return HttpSource(client, source="test", min_interval_s=0)


def mocked(answer: Answer, base_url: str = "https://source.test") -> HttpSource:
    client = httpx.Client(transport=httpx.MockTransport(answer), base_url=base_url)
    _OPEN.append(client)
    return HttpSource(client, source="test", min_interval_s=0, sleep=lambda s: None)


# RDAP


def test_the_registry_record_gives_dates_registrar_and_name_servers(server: RunningServer) -> None:
    registry = rdap.Rdap(http(), bootstrap_url=server.rdap_bootstrap)
    looked = registry.lookup("datavector.example")
    assert looked is not None
    registration, fetched = looked
    assert registration.found
    assert registration.domain == "datavector.example"
    assert registration.registered_on == date(2023, 3, 2)
    assert registration.expires_on == date(2027, 1, 1)
    assert registration.registrar == "Вигадані Імена ТОВ"
    assert registration.nameservers == ("ns1.hosting.example", "ns2.hosting.example")
    assert fetched.url.endswith("/rdap/example/domain/datavector.example")


def test_a_domain_no_registry_holds_and_a_zone_without_rdap(server: RunningServer) -> None:
    registry = rdap.Rdap(http(), bootstrap_url=server.rdap_bootstrap)
    looked = registry.lookup("shop.nosuch.example")
    assert looked is not None
    assert looked[0].found is False
    assert looked[0].domain == "nosuch.example"
    assert looked[1].status == 404
    assert registry.lookup("nosuch.com") is None


def bootstrap(*services: tuple[list[str], list[str]]) -> httpx.Response:
    return httpx.Response(200, json={"version": "1.0", "services": [list(s) for s in services]})


def test_the_bootstrap_is_read_once_and_only_usable_servers_are_kept() -> None:
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        if request.url.path == "/dns.json":
            return bootstrap(
                (["ua"], ["http://rdap.example.net/", "https://rdap.hostmaster.ua/"]),
                (["xyz"], ["http://rdap.example.net/"]),
            )
        return httpx.Response(404)

    registry = rdap.Rdap(mocked(answer), bootstrap_url="https://data.test/dns.json")
    assert registry.servers() == {"ua": "https://rdap.hostmaster.ua/"}
    assert registry.lookup("shop.example.com.ua") is not None
    assert registry.lookup("example.xyz") is None
    assert asked == [
        "/dns.json",
        "/domain/shop.example.com.ua",
        "/domain/example.com.ua",
        "/domain/com.ua",
    ]


@pytest.mark.parametrize(
    ("domain_answer", "message"),
    [
        (httpx.Response(200, json={"objectClassName": "entity"}), "is not a domain"),
        (httpx.Response(200, json={"ldhName": "x"}), "unexpected shape"),
        (httpx.Response(200, text="<html>"), "did not return JSON"),
    ],
)
def test_registry_answers_of_the_wrong_kind_are_refused(
    domain_answer: httpx.Response, message: str
) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/dns.json":
            return bootstrap((["ua"], ["https://rdap.test/"]))
        return domain_answer

    registry = rdap.Rdap(mocked(answer), bootstrap_url="https://data.test/dns.json")
    with pytest.raises(SourceError, match=message):
        registry.lookup("example.ua")


def test_a_missing_bootstrap_file_is_a_source_error() -> None:
    registry = rdap.Rdap(mocked(lambda r: httpx.Response(404)), bootstrap_url="https://d.test/x")
    with pytest.raises(SourceError, match="bootstrap file answered HTTP 404"):
        registry.lookup("example.ua")


def test_registrar_names_come_from_the_vcard_and_odd_dates_are_left_out() -> None:
    record = {
        "objectClassName": "domain",
        "ldhName": "EXAMPLE.UA",
        "events": [{"eventAction": "registration", "eventDate": "not a date"}],
        "entities": [
            {"roles": ["registrant"], "vcardArray": ["vcard", [["fn", {}, "text", "Person"]]]},
            {"roles": ["registrar"], "vcardArray": ["vcard"]},
            {"roles": ["registrar"], "vcardArray": ["vcard", [["org", {}, "text", "X"], "odd"]]},
            {"roles": ["registrar"], "vcardArray": ["vcard", [["fn", {}, "text", "Reg UA"]]]},
        ],
    }

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/dns.json":
            return bootstrap((["ua"], ["https://rdap.test/"]))
        return httpx.Response(200, json=record)

    looked = rdap.Rdap(mocked(answer), bootstrap_url="https://data.test/dns.json").lookup(
        "example.ua"
    )
    assert looked is not None
    assert looked[0].registrar == "Reg UA"
    assert looked[0].registered_on is None
    record["entities"] = record["entities"][:3]
    registry = rdap.Rdap(mocked(answer), bootstrap_url="https://data.test/dns.json")
    unnamed = registry.lookup("example.ua")
    assert unnamed is not None
    assert unnamed[0].registrar is None


def test_plain_http_registries_are_used_only_on_this_machine() -> None:
    assert rdap.usable_server("https://rdap.verisign.com/com/v1/")
    assert rdap.usable_server("http://127.0.0.1:8000/rdap/example/")
    assert not rdap.usable_server("http://rdap.example.net/")
    assert not rdap.usable_server("ftp://rdap.example.net/")


# crt.sh


def test_certificates_are_counted_once_with_their_names_and_issuers(server: RunningServer) -> None:
    certificates, fetched = crtsh.CrtSh(http(server.crtsh)).search("sivert-data.example")
    assert certificates.count == 9  # each certificate is logged twice, as on crt.sh
    assert certificates.first_issued_on == date(2017, 5, 10)
    assert certificates.last_issued_on == date(2025, 5, 10)
    assert certificates.names == ("sivert-data.example", "www.sivert-data.example")
    assert certificates.issuers == ("Fictional Trust Services", "Synthetic Web Certificates")
    assert "output=json" in fetched.url
    none, _ = crtsh.CrtSh(http(server.crtsh)).search("nosuch.example")
    assert none.count == 0
    assert none.first_issued_on is None


def test_names_outside_the_domain_and_unreadable_issuers_are_left_out() -> None:
    rows = [
        {
            "id": 1,
            "issuer_ca_id": 7,
            "issuer_name": "C=US, O=Example CA, CN=R3",
            "name_value": "*.Example.ua\nexample.ua\nother.ua\nnotexample.ua",
            "not_before": "2019-01-02T00:00:00",
            "serial_number": "01",
        },
        {
            "id": 2,
            "issuer_ca_id": 8,
            "issuer_name": "CN=No Organisation",
            "name_value": "mail.example.ua",
            "not_before": "garbage",
        },
    ]
    certificates, _ = crtsh.CrtSh(mocked(lambda r: httpx.Response(200, json=rows))).search(
        "example.ua"
    )
    assert certificates.count == 2
    assert certificates.names == ("*.example.ua", "example.ua", "mail.example.ua")
    assert certificates.issuers == ("Example CA",)
    assert certificates.first_issued_on == date(2019, 1, 2)


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(404), "answered HTTP 404"),
        (httpx.Response(200, json=[{"id": "x"}]), "unexpected shape"),
        (httpx.Response(200, json={"error": "busy"}), "unexpected shape"),
        (httpx.Response(503), "still answered HTTP 503"),
    ],
)
def test_crtsh_problems_are_source_errors(response: httpx.Response, message: str) -> None:
    with pytest.raises(SourceError, match=message):
        crtsh.CrtSh(mocked(lambda r: response)).search("example.ua")


# Wayback CDX


def archive(server: RunningServer) -> wayback.Wayback:
    return wayback.Wayback(
        http(), can_save=False, archive_url=server.wayback, web_url=server.wayback
    )


def test_the_capture_history_counts_months_with_links_to_see_them(server: RunningServer) -> None:
    history, fetched = archive(server).history("northgate-signals.example")
    assert history.months == 13
    assert history.first_on == date(2021, 8, 15)
    assert history.last_on == date(2025, 8, 15)
    assert sum(history.by_year.values()) == 13
    assert "collapse=timestamp%3A6" in fetched.url
    links = archive(server).links("northgate-signals.example", history)
    assert links == {
        "calendar": f"{server.wayback}/web/*/northgate-signals.example/*",
        "first": f"{server.wayback}/web/20210815/northgate-signals.example",
        "last": f"{server.wayback}/web/20250815/northgate-signals.example",
    }
    none, _ = archive(server).history("nosuch.example")
    assert none == ArchiveHistory(0, None, None)
    assert archive(server).links("nosuch.example", none) == {}


@pytest.mark.parametrize(
    ("response", "months"),
    [
        (httpx.Response(200, content=b""), 0),
        (httpx.Response(200, json=[]), 0),
        (httpx.Response(200, json=[["timestamp", "statuscode"], ["2019", "200"]]), 0),
        (httpx.Response(200, json=[["timestamp", "statuscode"], ["20190115000000", "200"]]), 1),
    ],
)
def test_empty_and_odd_capture_lists_count_what_they_can(
    response: httpx.Response, months: int
) -> None:
    archive = wayback.Wayback(mocked(lambda r: response), can_save=False)
    assert archive.history("example.ua")[0].months == months


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(404), "answered HTTP 404"),
        (httpx.Response(200, json={"rows": 1}), "unexpected shape"),
    ],
)
def test_capture_index_problems_are_source_errors(response: httpx.Response, message: str) -> None:
    archive = wayback.Wayback(mocked(lambda r: response), can_save=False)
    with pytest.raises(SourceError, match=message):
        archive.history("example.ua")


# Platforms


def platform(kind: type[accounts.PlatformSource], server: RunningServer) -> accounts.AccountSource:
    return kind(http(server.platform(kind.platform)))


@pytest.mark.parametrize(
    ("kind", "username", "display_name", "created"),
    [
        (accounts.GitHub, "OLISHCHYNSKA", "Oksana Lishchynska", "2015-03-02"),
        (accounts.GitLab, "VSavchyn", "Veronika Savchyn", None),
        (accounts.Bluesky, "olishchynska", "Оксана Ліщинська", "2023-08-14"),
    ],
)
def test_an_existing_account_comes_back_as_the_platform_writes_it(
    server: RunningServer,
    kind: type[accounts.PlatformSource],
    username: str,
    display_name: str,
    created: str | None,
) -> None:
    found = platform(kind, server).lookup(username)
    assert found.account is not None
    assert found.account.username == username.lower()
    assert found.account.display_name == display_name
    assert found.account.created_on == created
    assert found.account.platform == kind.platform
    assert found.account.profile_url.endswith(
        username.lower() + (".bsky.social" if kind is accounts.Bluesky else "")
    )


@pytest.mark.parametrize(
    "kind",
    [
        accounts.GitHub,
        accounts.GitLab,
        accounts.Codeberg,
        accounts.Bluesky,
        accounts.Mastodon,
        accounts.HackerNews,
    ],
)
def test_each_platform_says_no_such_user_in_its_own_way(
    server: RunningServer, kind: type[accounts.PlatformSource]
) -> None:
    missing = platform(kind, server).lookup("nobody-here")
    assert missing.account is None
    assert missing.fetched.status in (200, 400, 404)


def answering(body: object, status: int = 200) -> HttpSource:
    return mocked(lambda r: httpx.Response(status, json=body))


def test_found_accounts_on_the_other_platforms_are_read_too() -> None:
    codeberg = accounts.Codeberg(
        answering({"login": "vsavchyn", "full_name": " ", "created": "2020-02-03T10:00:00+01:00"})
    ).lookup("vsavchyn")
    assert codeberg.account is not None
    assert codeberg.account.display_name is None
    assert codeberg.account.created_on == "2020-02-03"
    for created in ("bad", "2020-13-45T00:00:00Z"):
        mastodon = accounts.Mastodon(
            answering({"username": "tostapchuk", "display_name": "Taras", "created_at": created})
        ).lookup("tostapchuk")
        assert mastodon.account is not None
        assert mastodon.account.created_on is None
    hn = accounts.HackerNews(answering({"id": "TOstapchuk", "created": 1199145600})).lookup(
        "TOstapchuk"
    )
    assert hn.account is not None
    assert hn.account.created_on == "2008-01-01"
    assert hn.account.profile_url == "https://news.ycombinator.com/user?id=TOstapchuk"
    organisation = accounts.GitHub(
        answering({"login": "altair-eng", "type": "Organization", "name": None})
    ).lookup("altair-eng")
    assert organisation.account is not None
    assert organisation.account.kind == "organisation"


@pytest.mark.parametrize(
    ("kind", "body", "status", "message"),
    [
        (accounts.GitHub, {"name": "no login"}, 200, "unexpected shape"),
        (accounts.GitLab, {"username": "not a list"}, 200, "unexpected shape"),
        (accounts.Bluesky, {"error": "RateLimit", "message": "Slow down"}, 400, "Slow down"),
        (accounts.HackerNews, {"karma": 1}, 200, "unexpected shape"),
    ],
)
def test_odd_platform_answers_are_source_errors(
    kind: type[accounts.PlatformSource], body: object, status: int, message: str
) -> None:
    with pytest.raises(SourceError, match=message):
        kind(answering(body, status)).lookup("tostapchuk")
