"""The HTTP API: authentication, error mapping, security headers and the routes.

Keys arrive as "Authorization: Bearer vl_...". Every route below /v1 needs one, and the
services check what the caller may see and do; the API decides nothing about access itself.
"""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text

from vetlab import __version__
from vetlab.api import graph, images, monitoring, presence
from vetlab.api.deps import RateLimiter
from vetlab.api.limits import BodyLimit, BodyTooLarge
from vetlab.api.routes import router
from vetlab.blobs import EvidenceIntegrityError
from vetlab.errors import (
    AuthenticationError,
    ConflictError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
    SourceError,
    VetlabError,
)
from vetlab.settings import Settings
from vetlab.wiring import Wiring, wired

log = logging.getLogger(__name__)

_STATUS = (
    (BodyTooLarge, 413),
    (AuthenticationError, 401),
    (NotFoundError, 404),
    (ForbiddenError, 403),
    (ConflictError, 409),
    (InvalidInputError, 422),
    (SourceError, 502),
)
_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
    "frame-ancestors 'none'",
}


def create_app(settings: Settings, clock: Callable[[], datetime] | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        with wired(settings) as wiring:
            app.state.wiring = wiring
            app.state.clock = clock or (lambda: datetime.now(UTC))
            app.state.limiter = RateLimiter(settings.screening_per_minute)
            log.info("api started", extra={"version": __version__})
            yield

    app = FastAPI(
        title="osint-vetting-lab",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.update(_SECURITY_HEADERS)
        return response

    @app.exception_handler(VetlabError)
    async def known_error(request: Request, error: VetlabError) -> JSONResponse:
        if isinstance(error, RateLimiter.Exceeded):
            return JSONResponse({"error": str(error)}, 429, headers={"Retry-After": "60"})
        if isinstance(error, EvidenceIntegrityError):
            log.error("evidence integrity check failed", extra={"path": request.url.path})
            return JSONResponse({"error": "stored evidence failed its integrity check"}, 500)
        status = next((code for kind, code in _STATUS if isinstance(error, kind)), 500)
        headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
        return JSONResponse({"error": str(error)}, status, headers=headers)

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/health/ready")
    def ready(request: Request) -> JSONResponse:
        wiring: Wiring = request.app.state.wiring
        try:
            with wiring.sessions() as session:
                session.execute(text("SELECT 1"))
        except Exception:  # noqa: BLE001 - any failure here means "not ready"
            return JSONResponse({"status": "database unavailable"}, 503)
        return JSONResponse({"status": "ok"})

    app.include_router(router)
    app.include_router(monitoring.router)
    app.include_router(images.router)
    app.include_router(graph.router)
    app.include_router(presence.router)
    app.add_middleware(BodyLimit)
    return app
