"""Public Telegram channels through their web preview, https://t.me/s/<channel>?q=<words>.

The preview is the page Telegram serves anyone without logging in; it needs no account, so
no account is used, real or invented. Only channels the operator lists in monitoring.yaml
are searched, at a slow pace. Posts come back as plain text, never as markup.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import quote

from vetlab.errors import InvalidInputError
from vetlab.sources.http import Fetched, HttpSource
from vetlab.sources.text import html_to_text

SOURCE = "telegram"
BASE_URL = "https://t.me"
MIN_INTERVAL_S = 3.0
_CHANNEL = re.compile(r"[A-Za-z][A-Za-z0-9_]{3,31}")


@dataclass(frozen=True)
class Post:
    channel: str
    post_id: str  # "channel/123"
    url: str
    published: datetime | None
    text: str


@dataclass
class _Open:
    post_id: str
    published: str | None = None
    html: list[str] = field(default_factory=list)


class _PreviewParser(HTMLParser):
    """Collects each message block's data-post id, time and text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.posts: list[_Open] = []
        self._current: _Open | None = None
        self._text_depth = 0  # depth of open divs inside the message text, 0 when outside
        self._div_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        classes = (values.get("class") or "").split()
        if tag == "div":
            self._div_depth += 1
            if "tgme_widget_message" in classes and values.get("data-post"):
                self._current = _Open(str(values["data-post"]))
                self.posts.append(self._current)
            elif self._current is not None and "tgme_widget_message_text" in classes:
                self._text_depth = 1
                return
            elif self._text_depth:
                self._text_depth += 1
        if tag == "time" and self._current is not None and values.get("datetime"):
            self._current.published = values["datetime"]
        if self._text_depth:
            self._current_html(f"<{tag}>")

    def handle_endtag(self, tag: str) -> None:
        if self._text_depth:
            if tag == "div":
                self._text_depth -= 1
                if not self._text_depth:
                    return
            self._current_html(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self._text_depth:
            self._current_html(data)

    def handle_entityref(self, name: str) -> None:
        if self._text_depth:
            self._current_html(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._text_depth:
            self._current_html(f"&#{name};")

    def _current_html(self, text: str) -> None:
        if self._current is not None:
            self._current.html.append(text)


def parse_preview(channel: str, html: str, base_url: str = BASE_URL) -> list[Post]:
    parser = _PreviewParser()
    parser.feed(html)
    parser.close()
    posts = []
    for found in parser.posts:
        published = None
        if found.published:
            try:
                published = datetime.fromisoformat(found.published)
            except ValueError:
                published = None
        text = html_to_text("".join(found.html))
        if text:
            posts.append(
                Post(channel, found.post_id, f"{base_url}/{found.post_id}", published, text)
            )
    return posts


def check_channel(channel: str) -> str:
    name = channel.strip().removeprefix("@")
    if not _CHANNEL.fullmatch(name):
        raise InvalidInputError(f"{channel!r} is not a public channel name")
    return name


class TelegramPreview:
    source = SOURCE

    def __init__(self, http: HttpSource, base_url: str = BASE_URL) -> None:
        self._http = http
        self._base_url = base_url.rstrip("/")

    def search(self, channel: str, words: str) -> tuple[list[Post], Fetched]:
        """Posts of a public channel that the preview's own search finds for the words."""
        name = check_channel(channel)
        fetched = self._http.get(f"/s/{quote(name)}", {"q": words})
        if fetched.status == 404:
            return [], fetched
        return parse_preview(name, fetched.body.decode("utf-8", "replace"), self._base_url), fetched
