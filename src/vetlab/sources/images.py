"""Downloading an image an analyst found on a public page.

The URL is one a person typed, so the request goes through the same egress proxy as page
captures: every connection, redirects included, goes to an address the guard has checked,
and nothing reaches the internal network. The bytes come back undecoded; decoding is the
inspector's job, in the capture service's container when there is one.
"""

from collections.abc import Callable
from datetime import UTC, datetime

import httpx

from vetlab import __version__
from vetlab.core.images import MAX_IMAGE_BYTES, MEDIA_TYPES, DownloadedImage
from vetlab.errors import InvalidInputError, SourceError
from vetlab.sources.egress import BLOCKED_HEADER, egress_proxy, refusal
from vetlab.sources.netguard import UrlGuard

SOURCE = "image_download"
MAX_REDIRECTS = 5
USER_AGENT = f"osint-vetting-lab/{__version__} (pre-employment screening; image download)"
_ACCEPTED = frozenset(MEDIA_TYPES.values())


class ImageDownloader:
    def __init__(
        self,
        guard: UrlGuard,
        *,
        timeout_s: float = 30.0,
        max_bytes: int = MAX_IMAGE_BYTES,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._guard = guard
        self._timeout_s = timeout_s
        self._max_bytes = max_bytes
        self._now = now

    def download(self, url: str) -> DownloadedImage:
        target = self._guard.check(url)
        with egress_proxy(self._guard) as (proxy, blocked):
            try:
                return self._get(url, target, proxy)
            except httpx.ProxyError as error:
                # An HTTPS tunnel the guard refused.
                shown = blocked[0] if blocked else target
                raise SourceError(
                    SOURCE, f"{target} led to an address that is not allowed: {shown}"
                ) from error
            except httpx.TooManyRedirects as error:
                raise SourceError(
                    SOURCE, f"{target} redirected more than {MAX_REDIRECTS} times"
                ) from error
            except httpx.TimeoutException as error:
                raise SourceError(SOURCE, f"{target} timed out") from error
            except httpx.HTTPError as error:
                raise SourceError(SOURCE, f"could not download {target}: {error}") from error

    def _get(self, url: str, target: str, proxy: str) -> DownloadedImage:
        with (
            httpx.Client(
                proxy=proxy,
                trust_env=False,  # only our proxy, never one from the environment
                follow_redirects=True,
                max_redirects=MAX_REDIRECTS,
                timeout=httpx.Timeout(self._timeout_s),
                headers={"User-Agent": USER_AGENT, "Accept": ", ".join(sorted(_ACCEPTED))},
            ) as client,
            client.stream("GET", target) as response,
        ):
            blocked = response.headers.get(BLOCKED_HEADER)
            if blocked:
                raise SourceError(SOURCE, refusal(blocked, target))
            if response.status_code != 200:
                raise SourceError(SOURCE, f"{target} answered HTTP {response.status_code}")
            media_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if media_type not in _ACCEPTED:
                raise InvalidInputError(f"{target} is not an image ({media_type or 'no type'})")
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > self._max_bytes:
                raise InvalidInputError(f"{target} is larger than {self._max_bytes} bytes")
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > self._max_bytes:
                    raise InvalidInputError(f"{target} is larger than {self._max_bytes} bytes")
            if not body:
                raise SourceError(SOURCE, f"{target} sent an empty body")
            return DownloadedImage(url, str(response.url), media_type, bytes(body), self._now())
