"""HTTP access to one source: a polite pace, bounded retries and every response kept.

Each source gets its own `HttpSource` with the minimum interval its terms ask for. Answers
come back with their raw bytes and the time they were retrieved, because the response
itself is the evidence a finding cites. Credentials travel in headers, never in the URL,
so the URL recorded as evidence holds no secret.
"""

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlencode

import httpx

from vetlab.errors import SourceError

MAX_BODY_BYTES = 5 * 1024 * 1024
MAX_RETRY_WAIT_S = 60.0
_RETRYABLE = frozenset({429, 502, 503, 504})
_ANSWERS = frozenset({404})


@dataclass(frozen=True)
class Fetched:
    url: str  # path and query on the source's host
    status: int
    body: bytes
    media_type: str
    retrieved_at: datetime

    def json(self, source: str) -> object:
        try:
            return json.loads(self.body)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise SourceError(source, f"{self.url} did not return JSON") from error


class HttpSource:
    def __init__(
        self,
        client: httpx.Client,
        *,
        source: str,
        min_interval_s: float,
        max_attempts: int = 4,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._client = client
        self.source = source
        self._min_interval_s = min_interval_s
        self._max_attempts = max_attempts
        self._sleep = sleep
        self._monotonic = monotonic
        self._now = now
        self._last_request: float | None = None

    def get(
        self,
        path: str,
        params: Mapping[str, str | int] | None = None,
        *,
        answers: frozenset[int] = _ANSWERS,
    ) -> Fetched:
        """GET a path. A status in `answers` (404 unless the source says otherwise) comes
        back as a response, for the adapter to read; other failures raise SourceError."""
        url = path + ("?" + urlencode(params) if params else "")
        return self._send("GET", url, None, answers)

    def post_form(self, path: str, form: Mapping[str, str]) -> Fetched:
        """POST a form, with the same pace, retries and limits as a GET."""
        return self._send("POST", path, dict(form), _ANSWERS)

    def _send(
        self, method: str, url: str, form: dict[str, str] | None, answers: frozenset[int]
    ) -> Fetched:
        for attempt in range(1, self._max_attempts + 1):
            self._keep_pace()
            status, body, media_type, headers = self._request(method, url, form)
            if status in _RETRYABLE and attempt < self._max_attempts:
                self._sleep(_retry_wait(headers.get("retry-after"), attempt))
                continue
            if status in (401, 403):
                raise SourceError(self.source, f"rejected the credentials (HTTP {status})")
            if status in _RETRYABLE:
                raise SourceError(
                    self.source, f"still answered HTTP {status} after {attempt} attempts"
                )
            if status >= 400 and status not in answers:
                raise SourceError(self.source, f"{url} answered HTTP {status}")
            recorded = str(self._client.base_url).rstrip("/") + url
            return Fetched(recorded, status, body, media_type, self._now())
        raise AssertionError("unreachable: the last attempt returns or raises")

    def _keep_pace(self) -> None:
        if self._last_request is not None:
            wait = self._min_interval_s - (self._monotonic() - self._last_request)
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._monotonic()

    def _request(
        self, method: str, url: str, form: dict[str, str] | None
    ) -> tuple[int, bytes, str, httpx.Headers]:
        try:
            with self._client.stream(method, url, data=form) as response:
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_BODY_BYTES:
                        raise SourceError(
                            self.source, f"{url} sent more than {MAX_BODY_BYTES} bytes"
                        )
                media_type = response.headers.get("content-type", "").split(";")[0].strip()
                return response.status_code, bytes(body), media_type, response.headers
        except httpx.TimeoutException as error:
            raise SourceError(self.source, f"{url} timed out") from error
        except httpx.TransportError as error:
            raise SourceError(self.source, f"could not reach the source: {error}") from error


def _retry_wait(retry_after: str | None, attempt: int) -> float:
    if retry_after is not None:
        try:
            return min(max(float(retry_after), 0.0), MAX_RETRY_WAIT_S)
        except ValueError:
            pass  # an HTTP date; fall back to backing off
    return min(2.0 ** (attempt - 1), MAX_RETRY_WAIT_S)
