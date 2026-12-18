"""A local stand-in for the real sources, serving the fictional world.

Paths, parameters, authentication and response shapes follow the real services, so the
same adapters run against it by changing only their base URL:

  /opensanctions/datasets/latest/default/targets.simple.csv   bulk download
  /edr/UO.zip                                                 bulk download
  /companies-house/...                                        Companies House API (basic auth)
  /courtlistener/api/rest/v4/search/                          CourtListener API (token)
  /gdelt/api/v2/doc/doc                                       GDELT DOC 2.0 article list
  /hibp/api/v3/breachedaccount/{account}                      Have I Been Pwned (key header)
  /telegram/s/{channel}?q=                                    Telegram channel preview
  /feeds/{name}.rss, /feeds/{name}.atom                       news and forum feeds
  /wayback/wayback/available, /wayback/save[/status/{job}]    Wayback Machine
  /news/{slug}, /in/{slug}, /topic/{id}, /ua/{id}             pages, on *.example host names
  /media/{file}                                               images on those pages

The pages use host names under .example; the demo's capture resolves those to this server,
so a saved page shows kyiv-ledger.example rather than a loopback address.
"""

import base64
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

import uvicorn
from fastapi import FastAPI, Form, Header, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

from vetlab.synthetic import files, images, media_files
from vetlab.synthetic.media import MEDIA_FILES, Media
from vetlab.synthetic.world import World, build_world

COMPANIES_HOUSE_PREFIX = "/companies-house"
COURTLISTENER_PREFIX = "/courtlistener"
OPENSANCTIONS_PATH = "/opensanctions/datasets/latest/default/targets.simple.csv"
EDR_PATH = "/edr/UO.zip"
GDELT_PREFIX = "/gdelt"
HIBP_PREFIX = "/hibp"
TELEGRAM_PREFIX = "/telegram"
WAYBACK_PREFIX = "/wayback"
HIBP_KEY = "synthetic"


def create_app(world: World | None = None, clock: Callable[[], datetime] | None = None) -> FastAPI:
    world = world or build_world()
    now = clock or (lambda: datetime.now(UTC))
    app = FastAPI(title="Synthetic sources", docs_url=None, redoc_url=None, openapi_url=None)
    _media_routes(app, world, now)
    _archive_routes(app, world, now)
    csv_bytes = files.opensanctions_csv(world)
    zip_bytes = files.edr_zip(world)

    @app.get(OPENSANCTIONS_PATH)
    def opensanctions() -> Response:
        return Response(csv_bytes, media_type="text/csv; charset=utf-8")

    @app.get(EDR_PATH)
    def edr() -> Response:
        return Response(zip_bytes, media_type="application/zip")

    @app.get(f"{COMPANIES_HOUSE_PREFIX}/search/officers")
    def search_officers(
        q: str = Query(min_length=1),
        items_per_page: int = Query(20, ge=1, le=100),
        authorization: str | None = Header(default=None),
    ) -> JSONResponse:
        _require_basic_auth(authorization)
        return JSONResponse(files.officer_search(world, q, items_per_page))

    @app.get(f"{COMPANIES_HOUSE_PREFIX}/officers/{{officer_id}}/appointments")
    def officer_appointments(
        officer_id: str, authorization: str | None = Header(default=None)
    ) -> JSONResponse:
        _require_basic_auth(authorization)
        return _found(files.appointments(world, officer_id))

    @app.get(f"{COMPANIES_HOUSE_PREFIX}/company/{{number}}")
    def company(number: str, authorization: str | None = Header(default=None)) -> JSONResponse:
        _require_basic_auth(authorization)
        return _found(files.company_profile(world, number))

    @app.get(f"{COMPANIES_HOUSE_PREFIX}/company/{{number}}/officers")
    def officers(number: str, authorization: str | None = Header(default=None)) -> JSONResponse:
        _require_basic_auth(authorization)
        return _found(files.company_officers(world, number))

    @app.get(f"{COURTLISTENER_PREFIX}/api/rest/v4/search/")
    def search_cases(
        q: str = Query(min_length=1), authorization: str | None = Header(default=None)
    ) -> JSONResponse:
        if not authorization or not authorization.startswith("Token ") or len(authorization) < 7:
            raise HTTPException(401, "Authentication credentials were not provided.")
        return JSONResponse(files.case_search(world, q))

    return app


def _media_routes(app: FastAPI, world: World, now: Callable[[], datetime]) -> None:
    media = world.media

    @app.get(f"{GDELT_PREFIX}/api/v2/doc/doc")
    def gdelt(
        request: Request,
        query: str,
        startdatetime: str,
        enddatetime: str,
        mode: str = "ArtList",
        fmt: Annotated[str, Query(alias="format")] = "json",
    ) -> Response:
        if mode != "ArtList" or fmt != "json":
            return Response(b"Unsupported mode or format.", media_type="text/plain")
        port = request.url.port or 80
        body = media_files.gdelt_artlist(media, query, startdatetime, enddatetime, now, port)
        kind = "application/json" if body.startswith(b"{") else "text/plain"
        return Response(body, media_type=kind)

    @app.get(f"{HIBP_PREFIX}/api/v3/breachedaccount/{{account}}")
    def breached(account: str, hibp_api_key: Annotated[str | None, Header()] = None) -> Response:
        if hibp_api_key != HIBP_KEY:
            return JSONResponse({"statusCode": 401, "message": "Access denied"}, 401)
        body = media_files.breaches_json(media, account)
        if body is None:
            return Response(status_code=404)
        return Response(body, media_type="application/json")

    @app.get(f"{TELEGRAM_PREFIX}/s/{{channel}}")
    def channel(request: Request, channel: str, q: str = "") -> Response:
        base = str(request.base_url).rstrip("/") + TELEGRAM_PREFIX
        page = media_files.telegram_preview(media, channel, q, now, base)
        if page is None:
            return Response(status_code=404)
        return HTMLResponse(page)

    @app.get("/feeds/{name}.{kind}")
    def feed(request: Request, name: str, kind: str) -> Response:
        body = media_files.feed_xml(media, name, now, request.url.port or 80)
        if body is None or kind not in ("rss", "atom"):
            return Response(status_code=404)
        media_type = "application/rss+xml" if kind == "rss" else "application/atom+xml"
        return Response(body, media_type=media_type)


def _archive_routes(app: FastAPI, world: World, now: Callable[[], datetime]) -> None:
    """The Wayback Machine, and the pages on the fictional sites that captures open."""
    media = world.media
    jobs: dict[str, str] = {}

    @app.get(f"{WAYBACK_PREFIX}/wayback/available")
    def available(url: str) -> JSONResponse:
        return JSONResponse(media_files.wayback_available(media, url, now))

    @app.post(f"{WAYBACK_PREFIX}/save")
    def save(
        url: Annotated[str, Form()], authorization: Annotated[str | None, Header()] = None
    ) -> JSONResponse:
        if not authorization or not authorization.startswith("LOW "):
            return JSONResponse({"status": "error", "message": "You need to be logged in"}, 401)
        job = media_files.wayback_job(url)
        jobs[job] = url
        return JSONResponse({"url": url, "job_id": job})

    @app.get(f"{WAYBACK_PREFIX}/save/status/{{job}}")
    def save_status(job: str) -> JSONResponse:
        if job not in jobs:
            return JSONResponse({"status": "error", "message": "Job not found"})
        stamp = now().astimezone(UTC).strftime("%Y%m%d%H%M%S")
        return JSONResponse(
            {"status": "success", "job_id": job, "timestamp": stamp, "original_url": jobs[job]}
        )

    pages = (
        ("/news/{slug}", media_files.article_page),
        ("/in/{slug}", media_files.profile_page),
        ("/topic/{slug}", media_files.entry_page),
        ("/ua/{slug}", media_files.entry_page),
    )
    for path, render in pages:
        app.add_api_route(path, _page_route(media, render), methods=["GET"])

    @app.get("/media/{file_name}")
    def media_file(file_name: str) -> Response:
        name = MEDIA_FILES.get(file_name)
        if name is None:
            return Response(status_code=404)
        picture = images.image(name, now())
        return Response(picture.data, media_type=picture.media_type)


def _page_route(
    media: Media, render: Callable[[Media, str], str | None]
) -> Callable[[str], Response]:
    def page(slug: str) -> Response:
        html = render(media, slug)
        return Response(status_code=404) if html is None else HTMLResponse(html)

    return page


def _require_basic_auth(header: str | None) -> None:
    """Companies House takes the key as the basic-auth user name, with no password."""
    if header and header.startswith("Basic "):
        try:
            user, _, _ = base64.b64decode(header[6:]).decode().partition(":")
        except (ValueError, UnicodeDecodeError):
            user = ""
        if user:
            return
    raise HTTPException(401, "Invalid Authorization")


def _found(body: dict[str, object] | None) -> JSONResponse:
    if body is None:
        return JSONResponse({"errors": [{"error": "not-found", "type": "ch:service"}]}, 404)
    return JSONResponse(body)


@dataclass(frozen=True)
class RunningServer:
    base_url: str

    @property
    def companies_house(self) -> str:
        return self.base_url + COMPANIES_HOUSE_PREFIX

    @property
    def courtlistener(self) -> str:
        return self.base_url + COURTLISTENER_PREFIX

    @property
    def opensanctions_csv(self) -> str:
        return self.base_url + OPENSANCTIONS_PATH

    @property
    def edr_zip(self) -> str:
        return self.base_url + EDR_PATH

    @property
    def gdelt(self) -> str:
        return self.base_url + GDELT_PREFIX

    @property
    def hibp(self) -> str:
        return self.base_url + HIBP_PREFIX

    @property
    def telegram(self) -> str:
        return self.base_url + TELEGRAM_PREFIX

    @property
    def wayback(self) -> str:
        return self.base_url + WAYBACK_PREFIX

    @property
    def port(self) -> int:
        return int(self.base_url.rsplit(":", 1)[1])

    def feed(self, name: str, kind: str) -> str:
        return f"{self.base_url}/feeds/{name}.{kind}"

    def page(self, host: str, path: str) -> str:
        """A page on one of the fictional sites, as the capture sees it."""
        return f"http://{host}:{self.port}{path}"


@contextmanager
def serve_in_background(
    world: World | None = None, clock: Callable[[], datetime] | None = None
) -> Iterator[RunningServer]:
    """Run the synthetic sources on a free loopback port for as long as the block lasts."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    config = uvicorn.Config(create_app(world, clock), log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(
        target=server.run, kwargs={"sockets": [listener]}, name="synthetic-sources", daemon=True
    )
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("the synthetic sources server did not start")
        time.sleep(0.02)
    try:
        yield RunningServer(f"http://127.0.0.1:{port}")
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
