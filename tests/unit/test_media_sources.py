from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from vetlab.errors import InvalidInputError, SourceError
from vetlab.sources import feeds, gdelt, hibp, telegram, wayback
from vetlab.sources.http import HttpSource
from vetlab.sources.text import html_to_text
from vetlab.synthetic.server import HIBP_KEY, RunningServer, serve_in_background
from vetlab.synthetic.world import build_world

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
_OPEN: list[httpx.Client] = []


@pytest.fixture(autouse=True)
def _close_clients() -> Iterator[None]:
    yield
    while _OPEN:
        _OPEN.pop().close()


@pytest.fixture(scope="module")
def server() -> Iterator[RunningServer]:
    with serve_in_background(build_world(), lambda: NOW) as running:
        yield running


def http(base_url: str = "", headers: dict[str, str] | None = None) -> HttpSource:
    client = httpx.Client(base_url=base_url, headers=headers or {}, timeout=30)
    _OPEN.append(client)
    return HttpSource(client, source="test", min_interval_s=0)


def mocked(answer: Callable[[httpx.Request], httpx.Response]) -> HttpSource:
    client = httpx.Client(transport=httpx.MockTransport(answer), base_url="https://source.test")
    _OPEN.append(client)
    return HttpSource(client, source="test", min_interval_s=0, sleep=lambda s: None)


# GDELT


def test_gdelt_lists_the_articles_that_contain_the_phrase(server: RunningServer) -> None:
    articles, fetched = gdelt.Gdelt(http(server.gdelt)).search(
        "Taras Ostapchuk", NOW - timedelta(days=90), NOW
    )
    assert sorted(a.title for a in articles) == [
        "Supplier with a Russian co-founder won a drone-parts tender",
        "Taras Ostapchuk double sends Polissia Zhytomyr top of the table",
    ]
    assert articles[0].seen_at is not None
    assert articles[0].url.startswith("http://")
    assert "startdatetime=" in fetched.url


def test_gdelt_keeps_to_the_window_it_is_given(server: RunningServer) -> None:
    articles, _ = gdelt.Gdelt(http(server.gdelt)).search(
        "Taras Ostapchuk", NOW - timedelta(days=20), NOW
    )
    assert [a.title for a in articles] == [
        "Supplier with a Russian co-founder won a drone-parts tender"
    ]
    none, _ = gdelt.Gdelt(http(server.gdelt)).search("Nobody Here", NOW - timedelta(days=9), NOW)
    assert none == []


@pytest.mark.parametrize("phrase", ["Ostapchuk", "Li Wu", '""'])
def test_gdelt_refuses_phrases_it_would_reject(phrase: str) -> None:
    with pytest.raises(SourceError, match="too short"):
        gdelt.Gdelt(http()).search(phrase, NOW, NOW)


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(200, text="Please limit requests to one every 5 seconds"), "refused"),
        (httpx.Response(200, json={"articles": [{"title": "no url"}]}), "unexpected shape"),
        (httpx.Response(404), "404"),
    ],
)
def test_gdelt_errors_name_the_problem(response: httpx.Response, message: str) -> None:
    with pytest.raises(SourceError, match=message):
        gdelt.Gdelt(mocked(lambda request: response)).search("Taras Ostapchuk", NOW, NOW)


def test_gdelt_dates_that_cannot_be_read_are_left_out() -> None:
    assert gdelt.parse_seendate("20261218T093000Z") == datetime(2026, 12, 18, 9, 30, tzinfo=UTC)
    assert gdelt.parse_seendate("yesterday") is None


# Have I Been Pwned


def test_breaches_come_back_oldest_first_with_their_data_kinds(server: RunningServer) -> None:
    source = hibp.Hibp(http(server.hibp, {"hibp-api-key": HIBP_KEY}))
    breaches, fetched = source.breaches(" V.Savchyn@mail.example ")
    assert [b.name for b in breaches] == ["VyshyvankaMarket", "PasteBay"]
    assert breaches[1].data_classes == ("Email addresses", "Passwords")
    assert breaches[0].breach_date == date(2021, 3, 2)
    assert fetched.url.endswith("/v.savchyn%40mail.example?truncateResponse=false")
    assert source.breaches("o.lishchynska@mail.example")[0] == []


def test_a_wrong_key_is_a_source_error(server: RunningServer) -> None:
    with pytest.raises(SourceError, match="credentials"):
        hibp.Hibp(http(server.hibp, {"hibp-api-key": "wrong"})).breaches("a@b.example")


@pytest.mark.parametrize("text", ["not-an-address", "a@b", "a b@c.example", "@c.example"])
def test_addresses_are_checked_before_they_are_sent(text: str) -> None:
    with pytest.raises(InvalidInputError, match="not an email address"):
        hibp.check_email(text)


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(200, json={"Name": "x"}), "did not return a list"),
        (httpx.Response(200, json=[{"Name": "x"}]), "unexpected shape"),
    ],
)
def test_hibp_answers_of_the_wrong_shape_are_refused(
    response: httpx.Response, message: str
) -> None:
    with pytest.raises(SourceError, match=message):
        hibp.Hibp(mocked(lambda request: response)).breaches("a@b.example")


# Feeds


def test_rss_and_atom_feeds_are_read_as_plain_text(server: RunningServer) -> None:
    reader = feeds.FeedReader(http())
    forum, _ = reader.read("it-forum", server.feed("it-forum", "rss"))
    news, _ = reader.read("kyiv-ledger-ua", server.feed("kyiv-ledger-ua", "atom"))
    assert [item.item_id for item in forum] == ["topic-4417", "topic-4418", "topic-4420"]
    assert forum[0].text.startswith("Вероніка Савчин пише в профілі")
    assert forum[0].published == NOW.replace(hour=9, minute=30) - timedelta(days=9)
    assert news[0].item_id == "urn:synthetic:borei-radio-modules"
    assert news[0].link is not None
    assert news[0].link.endswith("/ua/borei-radio-modules")
    with pytest.raises(SourceError, match="gone"):
        reader.read("missing", server.feed("missing", "rss"))


RDF = b"""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
  xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
  <item><title>Old style</title><link>https://site.example/1</link>
  <dc:date>2026-12-01T10:00:00</dc:date>
  <description>&lt;b&gt;Bold&lt;/b&gt; text</description></item>
</rdf:RDF>"""


def test_older_and_odder_feeds_still_parse() -> None:
    [item] = feeds.parse_feed("rdf", RDF)
    assert (item.item_id, item.text) == ("https://site.example/1", "Bold text")
    assert item.published == datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    undated = (
        b"<rss><channel><item><guid>g</guid><title>t</title><pubDate>soon</pubDate></item>"
        b"</channel></rss>"
    )
    [loose] = feeds.parse_feed("loose", undated)
    assert loose.published is None
    assert feeds.newer_than([loose], NOW) == [loose]
    assert (
        feeds.parse_feed(
            "empty", b"<rss><channel><item><title>no id</title></item></channel></rss>"
        )
        == []
    )


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (b"<rss><channel>", "not a readable feed"),
        (b'<!DOCTYPE x [<!ENTITY e "boom">]><rss>&e;</rss>', "not a readable feed"),
        (b"<html><body>hi</body></html>", "neither RSS nor Atom"),
    ],
)
def test_broken_or_hostile_feeds_are_refused(body: bytes, message: str) -> None:
    with pytest.raises(SourceError, match=message):
        feeds.parse_feed("bad", body)


def test_html_becomes_text_without_scripts_or_styles() -> None:
    html = "<p>One&nbsp;<b>two</b></p><script>alert(1)</script><style>p{}</style><br>three"
    assert html_to_text(html) == "One two\nthree"


# Telegram's channel preview


def test_channel_search_returns_the_posts_with_their_dates(server: RunningServer) -> None:
    preview = telegram.TelegramPreview(http(server.telegram), base_url=server.telegram)
    posts, fetched = preview.search("@kyiv_hardware_jobs", "Остапчук")
    assert [post.post_id for post in posts] == [
        "kyiv_hardware_jobs/1201",
        "kyiv_hardware_jobs/1202",
        "kyiv_hardware_jobs/1203",
    ]
    assert posts[0].url == f"{server.telegram}/kyiv_hardware_jobs/1201"
    assert posts[0].published == NOW.replace(hour=9, minute=30) - timedelta(days=5)
    assert "q=" in fetched.url
    assert preview.search("no_such_channel", "x")[0] == []


def test_the_preview_markup_is_read_as_plain_text() -> None:
    html = (
        '<div class="tgme_widget_message" data-post="chan/7"><div class="tgme_widget_message_text">'
        "Line&nbsp;one<br/>line <b>two</b> &amp; <div>nested</div> end</div>"
        '<time datetime="bad-date"></time></div>'
        '<div class="tgme_widget_message" data-post="chan/8"><div class="tgme_widget_message_text">'
        "</div></div>"
    )
    [post] = telegram.parse_preview("chan", html)
    assert post.text == "Line one\nline two &\nnested\nend"
    assert post.published is None


@pytest.mark.parametrize("name", ["abc", "has space", "https://t.me/x", "1starts_with_digit"])
def test_only_public_channel_names_are_searched(name: str) -> None:
    with pytest.raises(InvalidInputError, match="not a public channel name"):
        telegram.check_channel(name)


# The Wayback Machine


def archive(server: RunningServer, *, can_save: bool) -> wayback.Wayback:
    headers = {"Authorization": "LOW a:b"} if can_save else {}
    return wayback.Wayback(
        http(headers=headers), can_save=can_save, archive_url=server.wayback, web_url=server.wayback
    )


def test_the_newest_copy_is_found_and_saving_needs_keys(server: RunningServer) -> None:
    profile = server.page("profiles.example", "/in/veronika-savchyn")
    closest, _ = archive(server, can_save=False).closest(profile)
    assert closest is not None
    assert closest.url.startswith("https://web.archive.org/web/")
    assert closest.archived_at < NOW
    assert archive(server, can_save=False).closest("https://site.example/")[0] is None
    with pytest.raises(SourceError, match="needs Save Page Now keys"):
        archive(server, can_save=False).save(profile)


def test_a_save_is_a_job_whose_result_comes_later(server: RunningServer) -> None:
    saving = archive(server, can_save=True)
    job = saving.save("https://site.example/page")
    status = saving.status(job)
    assert status.state == "success"
    assert status.archived is not None
    assert status.archived.url.endswith("/https://site.example/page")
    assert saving.status("spn2-unknown").state == "error"
    with pytest.raises(SourceError, match="is not a job id"):
        saving.status("../../etc")


def test_a_refused_save_says_why() -> None:
    refusal = httpx.Response(200, json={"status": "error", "message": "blocked"})
    archive_ = wayback.Wayback(mocked(lambda request: refusal), can_save=True)
    with pytest.raises(SourceError, match="refused to save"):
        archive_.save("https://site.example/")


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (httpx.Response(404), "404"),
        (httpx.Response(200, json={"status": "weird"}), "unexpected shape"),
    ],
)
def test_archive_status_problems_are_source_errors(answer: httpx.Response, message: str) -> None:
    archive_ = wayback.Wayback(mocked(lambda request: answer), can_save=True)
    with pytest.raises(SourceError, match=message):
        archive_.status("spn2-x")


def test_archive_answers_without_dates_are_refused() -> None:
    closest = {"archived_snapshots": {"closest": {"available": True, "url": "x", "timestamp": "?"}}}
    source = wayback.Wayback(mocked(lambda r: httpx.Response(200, json=closest)), can_save=False)
    with pytest.raises(SourceError, match="unreadable timestamp"):
        source.closest("https://site.example/")
    finished = {"status": "success"}
    source = wayback.Wayback(mocked(lambda r: httpx.Response(200, json=finished)), can_save=True)
    with pytest.raises(SourceError, match="without a timestamp"):
        source.status("spn2-x")
    pending = {"status": "pending"}
    source = wayback.Wayback(mocked(lambda r: httpx.Response(200, json=pending)), can_save=True)
    assert source.status("spn2-x").state == "pending"


def test_forms_are_posted_with_the_same_retries_as_gets() -> None:
    calls: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(503 if len(calls) == 1 else 200, json={"job_id": "spn2-1"})

    fetched = mocked(answer).post_form("/save", {"url": "https://site.example/"})
    assert fetched.status == 200
    assert [c.method for c in calls] == ["POST", "POST"]
    assert calls[1].content == b"url=https%3A%2F%2Fsite.example%2F"
