"""Saving a public web page as evidence: a full-page screenshot and the HTML as rendered.

A headless Chromium opens the page through Playwright with no cookies, no session and no
stored state, so the capture shows what any visitor sees; no account is used to get past
a login wall. Every connection the browser makes, for redirects and subresources too, goes
through the egress proxy in egress.py, which refuses non-public addresses. Downloads,
service workers and WebSockets are refused.

The page is hostile until proven otherwise. The HTML is stored as a blob and never
rendered by this program; reports show the screenshot only.
"""

import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, WebSocketRoute, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from vetlab.errors import SourceError
from vetlab.sources.egress import BLOCKED_HEADER, egress_proxy, refusal
from vetlab.sources.netguard import UrlGuard

SOURCE = "web_capture"
VIEWPORT = {"width": 1280, "height": 900}
MAX_HEIGHT_PX = 12_000
MAX_HTML_BYTES = 10 * 1024 * 1024
SETTLE_MS = 3_000
_BROWSER_ARGS = [
    "--disable-background-networking",
    "--dns-prefetch-disable",
    "--disable-features=Translate,MediaRouter,OptimizationHints",
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--no-first-run",
    "--mute-audio",
]


@dataclass(frozen=True)
class PageCapture:
    requested_url: str
    final_url: str
    status: int | None
    title: str
    screenshot_png: bytes
    html: bytes
    captured_at: datetime
    complete: bool  # False when the page did not finish loading in time
    truncated: bool  # True when the screenshot stops at MAX_HEIGHT_PX
    blocked: tuple[str, ...]  # requests the guard refused


class Capturer(Protocol):
    def capture(self, url: str) -> PageCapture: ...


def _no_websockets(socket: WebSocketRoute) -> None:
    """Handling the socket without connecting it to the server keeps it closed."""
    socket.close(code=1008, reason="not allowed during capture")


class BrowserCapturer:
    def __init__(
        self,
        guard: UrlGuard,
        *,
        executable_path: str | None = None,
        sandbox: bool = True,
        timeout_s: float = 30.0,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._guard = guard
        self._executable_path = executable_path
        self._sandbox = sandbox
        self._timeout_ms = timeout_s * 1000
        self._now = now

    def capture(self, url: str) -> PageCapture:
        target = self._guard.check(url)
        try:
            with egress_proxy(self._guard) as (proxy, blocked), sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    executable_path=self._executable_path,
                    chromium_sandbox=self._sandbox,
                    args=_BROWSER_ARGS,
                    proxy={"server": proxy},
                )
                try:
                    context = browser.new_context(
                        viewport=VIEWPORT,  # type: ignore[arg-type]  # a TypedDict in stubs
                        accept_downloads=False,
                        service_workers="block",
                        locale="uk-UA",
                    )
                    context.route_web_socket("**/*", _no_websockets)
                    return self._open(context.new_page(), url, target, blocked)
                finally:
                    browser.close()
        except PlaywrightError as error:
            message = str(error).splitlines()[0] if str(error) else type(error).__name__
            raise SourceError(SOURCE, f"could not capture {target}: {message}") from error

    def _open(self, page: Page, url: str, target: str, blocked: Sequence[str]) -> PageCapture:
        started = time.monotonic()
        status: int | None = None
        complete = True
        try:
            response = page.goto(target, wait_until="load", timeout=self._timeout_ms)
        except PlaywrightTimeout:
            complete = False
        except PlaywrightError as error:
            if blocked:
                raise SourceError(
                    SOURCE, f"{target} led to an address that is not allowed: {blocked[0]}"
                ) from error
            raise
        else:
            marked = response.headers.get(BLOCKED_HEADER.lower()) if response else None
            if marked:
                raise SourceError(SOURCE, refusal(marked, target))
            status = response.status if response is not None else None
        if complete:
            left_ms = self._timeout_ms - (time.monotonic() - started) * 1000
            # Pages that keep polling never go idle; the load event is enough.
            with suppress(PlaywrightTimeout):
                page.wait_for_load_state("networkidle", timeout=max(1, min(SETTLE_MS, left_ms)))
        if urlsplit(page.url).scheme not in ("http", "https"):
            raise SourceError(SOURCE, f"{target} did not load ({len(blocked)} requests refused)")
        height = int(page.evaluate("Math.max(document.documentElement.scrollHeight, 1)"))
        truncated = height > MAX_HEIGHT_PX
        clip = {"x": 0, "y": 0, "width": VIEWPORT["width"], "height": MAX_HEIGHT_PX}
        png = page.screenshot(
            full_page=True,
            type="png",
            animations="disabled",
            timeout=self._timeout_ms,
            clip=clip if truncated else None,  # type: ignore[arg-type]  # a TypedDict in stubs
        )
        html = page.content().encode("utf-8")
        if len(html) > MAX_HTML_BYTES:
            raise SourceError(SOURCE, f"{target} rendered more than {MAX_HTML_BYTES} bytes")
        return PageCapture(
            url,
            page.url,
            status,
            " ".join(page.title().split())[:500],
            png,
            html,
            self._now(),
            complete,
            truncated,
            tuple(blocked),
        )
