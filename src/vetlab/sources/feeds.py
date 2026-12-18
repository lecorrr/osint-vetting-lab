"""RSS 2.0 and Atom feeds: news sites and forums the operator lists in monitoring.yaml.

Feeds are parsed with defusedxml (no entities, no external references) and their HTML is
reduced to plain text; nothing from a feed is ever rendered as markup.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from xml.etree.ElementTree import Element

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring

from vetlab.errors import SourceError
from vetlab.sources.http import Fetched, HttpSource
from vetlab.sources.text import html_to_text

SOURCE = "feeds"
MIN_INTERVAL_S = 1.0
MAX_ITEMS = 200


@dataclass(frozen=True)
class FeedItem:
    feed: str
    item_id: str
    title: str
    link: str | None
    published: datetime | None
    text: str


def parse_feed(feed: str, body: bytes) -> list[FeedItem]:
    """Items of an RSS 2.0 or Atom document, newest as the feed orders them."""
    try:
        root = fromstring(body)
    except (SyntaxError, DefusedXmlException) as error:
        raise SourceError(SOURCE, f"{feed} is not a readable feed: {error}") from error
    tag = _local(root.tag)
    if tag in {"rss", "RDF"}:
        entries = [e for e in root.iter() if _local(e.tag) == "item"]
        items = [_rss_item(feed, entry) for entry in entries]
    elif tag == "feed":
        items = [_atom_entry(feed, entry) for entry in root if _local(entry.tag) == "entry"]
    else:
        raise SourceError(SOURCE, f"{feed} is neither RSS nor Atom (root <{tag}>)")
    return [item for item in items if item.item_id][:MAX_ITEMS]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(element: Element, *names: str) -> str:
    for child in element:
        if _local(child.tag) in names and (child.text or "").strip():
            return (child.text or "").strip()
    return ""


def _rss_item(feed: str, item: Element) -> FeedItem:
    link = _child_text(item, "link") or None
    published = _rss_date(_child_text(item, "pubDate", "date"))
    body = _child_text(item, "encoded") or _child_text(item, "description")
    return FeedItem(
        feed,
        _child_text(item, "guid") or link or "",
        html_to_text(_child_text(item, "title")),
        link,
        published,
        html_to_text(body),
    )


def _atom_entry(feed: str, entry: Element) -> FeedItem:
    link = next(
        (
            child.get("href")
            for child in entry
            if _local(child.tag) == "link" and child.get("rel", "alternate") == "alternate"
        ),
        None,
    )
    published = _iso_date(_child_text(entry, "published", "updated"))
    body = _child_text(entry, "content") or _child_text(entry, "summary")
    return FeedItem(
        feed,
        _child_text(entry, "id") or link or "",
        html_to_text(_child_text(entry, "title")),
        link,
        published,
        html_to_text(body),
    )


def _rss_date(text: str) -> datetime | None:
    if not text:
        return None
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return _iso_date(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _iso_date(text: str) -> datetime | None:
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class FeedReader:
    source = SOURCE

    def __init__(self, http: HttpSource) -> None:
        self._http = http

    def read(self, name: str, url: str) -> tuple[list[FeedItem], Fetched]:
        fetched = self._http.get(url)
        if fetched.status == 404:
            raise SourceError(SOURCE, f"feed {name} is gone (HTTP 404)")
        return parse_feed(name, fetched.body), fetched


def newer_than(items: Iterable[FeedItem], since: datetime | None) -> list[FeedItem]:
    """Items published after `since`; undated items always count as new."""
    return [i for i in items if since is None or i.published is None or i.published > since]
