"""Page captures made by the capture service, in a container of its own.

The browser renders hostile pages, so in the compose stack it runs where there are no
secrets, no evidence volume and no route to the database. The API sends the service a URL
and gets the screenshot and the HTML back in this shape.
"""

import base64
from datetime import datetime

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from vetlab.errors import InvalidInputError, SourceError
from vetlab.sources.capture import SOURCE, PageCapture

CAPTURE_PATH = "/v1/capture"
MAX_RESPONSE_BYTES = 64 * 1024 * 1024


class CaptureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=8, max_length=2048)


class CaptureResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requested_url: str
    final_url: str
    status: int | None
    title: str
    captured_at: datetime
    complete: bool
    truncated: bool
    blocked: list[str]
    screenshot_png: str  # base64
    html: str  # base64

    @classmethod
    def of(cls, capture: PageCapture) -> "CaptureResult":
        return cls(
            requested_url=capture.requested_url,
            final_url=capture.final_url,
            status=capture.status,
            title=capture.title,
            captured_at=capture.captured_at,
            complete=capture.complete,
            truncated=capture.truncated,
            blocked=list(capture.blocked),
            screenshot_png=base64.b64encode(capture.screenshot_png).decode("ascii"),
            html=base64.b64encode(capture.html).decode("ascii"),
        )

    def capture(self) -> PageCapture:
        return PageCapture(
            self.requested_url,
            self.final_url,
            self.status,
            self.title,
            base64.b64decode(self.screenshot_png, validate=True),
            base64.b64decode(self.html, validate=True),
            self.captured_at,
            self.complete,
            self.truncated,
            tuple(self.blocked),
        )


class RemoteCapturer:
    """A Capturer that asks the capture service. The client carries the base URL, the
    token header and a timeout longer than the service's own."""

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def capture(self, url: str) -> PageCapture:
        try:
            response = self._client.post(CAPTURE_PATH, json=CaptureRequest(url=url).model_dump())
        except httpx.HTTPError as error:
            raise SourceError(SOURCE, f"the capture service is unreachable: {error}") from error
        detail = error_detail(response)
        if response.status_code == 422:
            raise InvalidInputError(detail)
        if response.status_code != 200:
            raise SourceError(
                SOURCE, f"the capture service answered {response.status_code}: {detail}"
            )
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise SourceError(SOURCE, "the capture service sent more than the limit")
        try:
            return CaptureResult.model_validate_json(response.content).capture()
        except (ValidationError, ValueError) as error:
            raise SourceError(SOURCE, "the capture service sent an unreadable answer") from error


def error_detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:200]
    detail = body.get("detail") if isinstance(body, dict) else None
    return str(detail)[:300] if detail else response.text[:200]
