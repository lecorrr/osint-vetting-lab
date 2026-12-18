"""The capture service, run as `vetlab capture-service`: the one place that handles content
nobody here made. It renders pages, downloads images and decodes them.

It is meant for a container of its own, holding the browser and nothing else: no database
credentials, no evidence volume, no route to the database network. If a hostile page or
image ever breaks out of the browser or a decoder, there is nothing there worth taking.
Callers send a shared token; one job runs at a time, because memory is the limit.
"""

import base64
import binascii
import hmac
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from vetlab import __version__
from vetlab.core.images import Downloader, Inspector
from vetlab.errors import InvalidInputError, SourceError
from vetlab.imaging.inspect import LocalInspector
from vetlab.sources.capture import BrowserCapturer, Capturer
from vetlab.sources.capture_client import CAPTURE_PATH, CaptureRequest, CaptureResult
from vetlab.sources.images import ImageDownloader
from vetlab.sources.imaging_client import (
    DOWNLOAD_PATH,
    INSPECT_PATH,
    DownloadRequest,
    DownloadResult,
    InspectRequest,
    InspectResult,
)
from vetlab.sources.netguard import UrlGuard


class CaptureSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VETLAB_", extra="ignore", frozen=True)

    capture_token: SecretStr = Field(min_length=24)
    browser_path: str | None = None
    browser_sandbox: bool = True
    capture_timeout_s: float = Field(default=30.0, gt=0, le=120)


def browser_capturer(settings: CaptureSettings) -> BrowserCapturer:
    return BrowserCapturer(
        UrlGuard(),
        executable_path=settings.browser_path,
        sandbox=settings.browser_sandbox,
        timeout_s=settings.capture_timeout_s,
    )


def create_capture_app(
    settings: CaptureSettings,
    capturer: Capturer | None = None,
    inspector: Inspector | None = None,
    downloader: Downloader | None = None,
) -> FastAPI:
    app = FastAPI(
        title="vetlab capture service",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    pages = capturer or browser_capturer(settings)
    images = inspector or LocalInspector()
    fetcher = downloader or ImageDownloader(UrlGuard(), timeout_s=settings.capture_timeout_s)
    one_at_a_time = threading.Lock()
    expected = f"Bearer {settings.capture_token.get_secret_value()}".encode()

    def authorise(authorization: str) -> None:
        if not hmac.compare_digest(authorization.encode(), expected):
            raise HTTPException(401, "a valid token is required")

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.post(CAPTURE_PATH)
    def capture(
        body: CaptureRequest, authorization: Annotated[str, Header()] = ""
    ) -> CaptureResult:
        authorise(authorization)
        with _answers(), one_at_a_time:
            return CaptureResult.of(pages.capture(body.url))

    @app.post(DOWNLOAD_PATH)
    def download(
        body: DownloadRequest, authorization: Annotated[str, Header()] = ""
    ) -> DownloadResult:
        authorise(authorization)
        with _answers(), one_at_a_time:
            return DownloadResult.of(fetcher.download(body.url))

    @app.post(INSPECT_PATH)
    def inspect(
        body: InspectRequest, authorization: Annotated[str, Header()] = ""
    ) -> InspectResult:
        authorise(authorization)
        try:
            data = base64.b64decode(body.data, validate=True)
        except binascii.Error as error:
            raise HTTPException(422, "the image data is not base64") from error
        with _answers(), one_at_a_time:
            return InspectResult.of(images.inspect(data))

    return app


@contextmanager
def _answers() -> Iterator[None]:
    """Refusals become 422 and failures of the far side 502, with the reason."""
    try:
        yield
    except InvalidInputError as error:
        raise HTTPException(422, str(error)) from error
    except SourceError as error:
        raise HTTPException(502, str(error)) from error
