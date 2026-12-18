"""The fictional media in the shapes the real services use: GDELT's article list, RSS and
Atom feeds, Telegram's channel preview, Have I Been Pwned's breach list, the Wayback
Machine's answers, and plain HTML pages for captures.
"""

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from html import escape
from xml.etree.ElementTree import Element, SubElement, tostring

from vetlab.synthetic.media import PROFILE_HOST, Article, Media

type Clock = Callable[[], datetime]

GDELT_STAMP = "%Y%m%dT%H%M%SZ"


def _at(clock: Clock, days_ago: int) -> datetime:
    moment = clock().astimezone(UTC) - timedelta(days=days_ago)
    return moment.replace(hour=9, minute=30, second=0, microsecond=0)


def article_url(article: Article, port: int) -> str:
    return f"http://{article.site}:{port}/news/{article.slug}"


def gdelt_artlist(media: Media, query: str, start: str, end: str, clock: Clock, port: int) -> bytes:
    """GDELT's ArtList for a quoted phrase; GDELT answers a bad query with plain text."""
    phrase = query.strip()
    if not (phrase.startswith('"') and phrase.endswith('"')) or len(phrase) < 5:
        return b"Your search contained a keyword that was too short or a phrase not in quotes."
    words = phrase.strip('"').casefold()
    since = datetime.strptime(start, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
    until = datetime.strptime(end, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
    found = []
    for article in media.articles:
        seen = _at(clock, article.days_ago)
        text = " ".join((article.title, *article.paragraphs)).casefold()
        if words in text and since <= seen <= until:
            found.append(
                {
                    "url": article_url(article, port),
                    "url_mobile": "",
                    "title": article.title,
                    "seendate": seen.strftime(GDELT_STAMP),
                    "socialimage": "",
                    "domain": article.site,
                    "language": article.language,
                    "sourcecountry": article.country,
                }
            )
    body = {"articles": found} if found else {}
    return json.dumps(body, ensure_ascii=False).encode()


def feed_xml(media: Media, name: str, clock: Clock, port: int) -> bytes | None:
    feed = next((f for f in media.feeds if f.name == name), None)
    if feed is None:
        return None
    entries = [e for e in media.entries if e.feed == name]
    if feed.kind == "rss":
        rss = Element("rss", version="2.0")
        channel = SubElement(rss, "channel")
        SubElement(channel, "title").text = feed.title
        SubElement(channel, "link").text = f"http://{feed.site}:{port}/"
        for entry in entries:
            item = SubElement(channel, "item")
            SubElement(item, "title").text = entry.title
            SubElement(item, "link").text = f"http://{feed.site}:{port}/topic/{entry.entry_id}"
            SubElement(item, "guid").text = entry.entry_id
            SubElement(item, "pubDate").text = _at(clock, entry.days_ago).strftime(
                "%a, %d %b %Y %H:%M:%S +0000"
            )
            SubElement(item, "description").text = f"<p>{escape(entry.body)}</p>"
        return bytes(tostring(rss, encoding="utf-8", xml_declaration=True))
    atom = Element("feed", xmlns="http://www.w3.org/2005/Atom")
    SubElement(atom, "title").text = feed.title
    for entry in entries:
        node = SubElement(atom, "entry")
        SubElement(node, "id").text = f"urn:synthetic:{entry.entry_id}"
        SubElement(node, "title").text = entry.title
        SubElement(node, "link", href=f"http://{feed.site}:{port}/ua/{entry.entry_id}")
        SubElement(node, "published").text = _at(clock, entry.days_ago).isoformat()
        SubElement(node, "content", type="html").text = f"<p>{escape(entry.body)}</p>"
    return bytes(tostring(atom, encoding="utf-8", xml_declaration=True))


def telegram_preview(media: Media, channel: str, query: str, clock: Clock, base: str) -> str | None:
    """t.me/s/<channel>?q=...: the channel's posts that contain the words, as Telegram's
    preview page marks them up."""
    if channel not in media.channels:
        return None
    wanted = query.casefold().strip()
    blocks = []
    for post in media.posts:
        if post.channel != channel or (wanted and wanted not in post.text.casefold()):
            continue
        moment = _at(clock, post.days_ago)
        blocks.append(
            '<div class="tgme_widget_message_wrap js-widget_message_wrap">'
            f'<div class="tgme_widget_message text_not_supported_wrap js-widget_message" '
            f'data-post="{channel}/{post.number}" data-view="x">'
            '<div class="tgme_widget_message_bubble">'
            f'<div class="tgme_widget_message_text js-message_text" dir="auto">'
            f"{escape(post.text)}</div>"
            '<div class="tgme_widget_message_footer"><div class="tgme_widget_message_info">'
            f'<a class="tgme_widget_message_date" href="{base}/{channel}/{post.number}">'
            f'<time datetime="{moment.isoformat()}" class="time">{moment:%H:%M}</time></a>'
            "</div></div></div></div></div>"
        )
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8"><title>Telegram</title></head>'
        f'<body><section class="tgme_channel_history js-message_history">{"".join(blocks)}'
        "</section></body></html>"
    )


def breaches_json(media: Media, account: str) -> bytes | None:
    found = [b for b in media.breaches if account.casefold() in b.emails]
    if not found:
        return None
    return json.dumps(
        [
            {
                "Name": b.name,
                "Title": b.title,
                "Domain": b.domain,
                "BreachDate": b.breach_date.isoformat(),
                "AddedDate": f"{b.added_date.isoformat()}T00:00:00Z",
                "ModifiedDate": f"{b.added_date.isoformat()}T00:00:00Z",
                "PwnCount": b.pwn_count,
                "Description": f"A fictional breach of {b.domain}.",
                "LogoPath": "",
                "DataClasses": list(b.data_classes),
                "IsVerified": b.verified,
                "IsFabricated": b.fabricated,
                "IsSensitive": False,
                "IsRetired": False,
                "IsSpamList": False,
                "IsMalware": False,
            }
            for b in found
        ]
    ).encode()


def wayback_available(media: Media, url: str, clock: Clock) -> dict[str, object]:
    for profile in media.profiles:
        if profile.archived_days_ago is not None and url.rstrip("/").endswith(
            f"/in/{profile.slug}"
        ):
            stamp = _at(clock, profile.archived_days_ago).strftime("%Y%m%d%H%M%S")
            return {
                "url": url,
                "archived_snapshots": {
                    "closest": {
                        "status": "200",
                        "available": True,
                        "url": f"http://web.archive.org/web/{stamp}/{url}",
                        "timestamp": stamp,
                    }
                },
            }
    return {"url": url, "archived_snapshots": {}}


def wayback_job(url: str) -> str:
    return "spn2-" + hashlib.sha256(url.encode()).hexdigest()[:32]


def page_html(
    title: str,
    paragraphs: tuple[str, ...],
    site: str,
    image: str | None = None,
    caption: str = "",
) -> str:
    body = "".join(f"<p>{escape(text)}</p>" for text in paragraphs)
    if image:
        body += (
            f'<figure><img src="/media/{escape(image)}" alt="" style="max-width:100%">'
            f"<figcaption><small>{escape(caption)}</small></figcaption></figure>"
        )
    return (
        '<!DOCTYPE html><html lang="uk"><head><meta charset="utf-8">'
        f"<title>{escape(title)}</title>"
        "<style>body{font-family:'DejaVu Sans',sans-serif;max-width:46em;margin:2em auto;"
        "color:#1d2433}header{border-bottom:2px solid #1d2433;margin-bottom:1em}"
        ".site{font-size:.8em;letter-spacing:.08em;text-transform:uppercase;color:#5a6478}"
        "</style></head>"
        f'<body><header><div class="site">{escape(site)}</div>'
        f"<h1>{escape(title)}</h1></header>{body}"
        "<footer><small>Synthetic page: every name here is invented.</small></footer>"
        "</body></html>"
    )


def article_page(media: Media, slug: str) -> str | None:
    article = next((a for a in media.articles if a.slug == slug), None)
    if article is None:
        return None
    return page_html(
        article.title, article.paragraphs, article.site, article.image, article.caption
    )


def profile_page(media: Media, slug: str) -> str | None:
    profile = next((p for p in media.profiles if p.slug == slug), None)
    if profile is None:
        return None
    return page_html(profile.name, (profile.headline, *profile.experience), PROFILE_HOST)


def entry_page(media: Media, entry_id: str) -> str | None:
    entry = next((e for e in media.entries if e.entry_id == entry_id), None)
    if entry is None:
        return None
    return page_html(entry.title, (entry.body, f"- {entry.author}"), entry.feed)
