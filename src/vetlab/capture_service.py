"""The capture service: an HTTP service that only renders pages, run as `vetlab capture-service`.

It is meant for a container of its own, holding the browser and nothing else: no database
credentials, no evidence volume, no route to the database network. If a hostile page ever
breaks out of the browser, there is nothing there worth taking. Callers send a shared
token; one capture runs at a time, because memory is the limit.
"""

import hmac
import threading
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from vetlab import __version__
from vetlab.errors import InvalidInputError, SourceError
from vetlab.sources.capture import BrowserCapturer, Capturer
from vetlab.sources.capture_client import CAPTURE_PATH, CaptureRequest, CaptureResult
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


def create_capture_app(settings: CaptureSettings, capturer: Capturer | None = None) -> FastAPI:
    app = FastAPI(
        title="vetlab capture service",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    pages = capturer or browser_capturer(settings)
    one_at_a_time = threading.Lock()
    expected = f"Bearer {settings.capture_token.get_secret_value()}".encode()

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.post(CAPTURE_PATH)
    def capture(
        body: CaptureRequest, authorization: Annotated[str, Header()] = ""
    ) -> CaptureResult:
        if not hmac.compare_digest(authorization.encode(), expected):
            raise HTTPException(401, "a valid token is required")
        try:
            with one_at_a_time:
                return CaptureResult.of(pages.capture(body.url))
        except InvalidInputError as error:
            raise HTTPException(422, str(error)) from error
        except SourceError as error:
            raise HTTPException(502, str(error)) from error

    return app
