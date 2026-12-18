"""Image downloads through the egress guard, against a site on loopback."""

import base64
import http.server
import json
import socketserver
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from tests.pictures import jpeg
from vetlab.capture_service import CaptureSettings, create_capture_app
from vetlab.core.images import DownloadedImage, ImageReport
from vetlab.errors import InvalidInputError, SourceError
from vetlab.imaging.inspect import LocalInspector
from vetlab.sources.images import ImageDownloader
from vetlab.sources.imaging_client import (
    DOWNLOAD_PATH,
    INSPECT_PATH,
    DownloadResult,
    InspectResult,
    RemoteImaging,
)
from vetlab.sources.netguard import UnsafeUrlError, UrlGuard, loopback

PHOTO = jpeg(gps=(50.4501, 30.5234))
TOKEN = "i" * 32


class _Site(http.server.BaseHTTPRequestHandler):
    port: int

    def log_message(self, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        routes = {
            "/photo.jpg": (200, "image/jpeg; charset=binary", PHOTO),
            "/page.html": (200, "text/html", b"<html></html>"),
            "/empty.jpg": (200, "image/jpeg", b""),
            "/missing.jpg": (404, "text/plain", b"no"),
        }
        if self.path == "/moved.jpg":
            self._redirect(f"http://images.example:{self.port}/photo.jpg")
        elif self.path == "/inside":
            self._redirect(f"http://lan.example:{self.port}/photo.jpg")
        elif self.path == "/inside-tls":
            self._redirect(f"https://lan.example:{self.port}/photo.jpg")
        elif self.path == "/loop":
            self._redirect("/loop")
        elif self.path == "/to-ftp":
            self._redirect("ftp://images.example/photo.jpg")
        elif self.path == "/slow.jpg":
            time.sleep(1.5)
            self._redirect("/photo.jpg")
        elif self.path == "/chunked.jpg":
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.end_headers()  # no length: the body is read until the server closes
            self.wfile.write(PHOTO)
            self.close_connection = True
        else:
            status, kind, body = routes.get(self.path, (404, "text/plain", b"no"))
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def _redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def handle_error(self, request: object, client_address: object) -> None:
        pass  # a client that stops reading an oversized body is expected here


@pytest.fixture(scope="module")
def port() -> Iterator[int]:
    server = _Server(("127.0.0.1", 0), _Site)
    _Site.port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.start()
    yield _Site.port
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def resolve(host: str, port: int) -> list[str]:
    """images.example is the site; lan.example stands for an internal address."""
    return {"images.example": ["127.0.0.1"], "lan.example": ["10.0.0.7"]}.get(host, [])


def downloader(max_bytes: int = 20 * 1024 * 1024) -> ImageDownloader:
    guard = UrlGuard(rule=loopback, resolver=resolve, ports=None)
    return ImageDownloader(guard, timeout_s=5, max_bytes=max_bytes)


def test_an_image_is_downloaded_with_where_it_ended_up(port: int) -> None:
    got = downloader().download(f"http://images.example:{port}/moved.jpg")
    assert got.data == PHOTO
    assert got.media_type == "image/jpeg"
    assert got.requested_url.endswith("/moved.jpg")
    assert got.final_url == f"http://images.example:{port}/photo.jpg"
    assert got.retrieved_at.tzinfo is not None


def test_a_body_without_a_length_is_read_to_the_end(port: int) -> None:
    assert downloader().download(f"http://images.example:{port}/chunked.jpg").data == PHOTO


@pytest.mark.parametrize(
    ("path", "error", "message"),
    [
        ("/page.html", InvalidInputError, "is not an image"),
        ("/missing.jpg", SourceError, "HTTP 404"),
        ("/empty.jpg", SourceError, "empty body"),
        ("/inside", SourceError, "not allowed"),
        ("/inside-tls", SourceError, "not allowed"),
        ("/loop", SourceError, "redirected more than"),
    ],
)
def test_downloads_that_go_wrong_say_why(
    port: int, path: str, error: type[Exception], message: str
) -> None:
    with pytest.raises(error, match=message):
        downloader().download(f"http://images.example:{port}{path}")


def test_a_slow_site_times_out(port: int) -> None:
    guard = UrlGuard(rule=loopback, resolver=resolve, ports=None)
    with pytest.raises(SourceError, match="timed out"):
        ImageDownloader(guard, timeout_s=0.5).download(f"http://images.example:{port}/slow.jpg")


def test_a_redirect_to_another_protocol_is_not_followed(port: int) -> None:
    with pytest.raises(SourceError, match="could not download"):
        downloader().download(f"http://images.example:{port}/to-ftp")


@pytest.mark.parametrize("path", ["/photo.jpg", "/chunked.jpg"])
def test_images_over_the_limit_are_refused(port: int, path: str) -> None:
    with pytest.raises(InvalidInputError, match="larger than 1000 bytes"):
        downloader(max_bytes=1000).download(f"http://images.example:{port}{path}")


@pytest.mark.parametrize(
    "url", ["http://lan.example/photo.jpg", "ftp://images.example/photo.jpg", "http://nowhere/"]
)
def test_addresses_the_guard_refuses_are_never_requested(url: str) -> None:
    with pytest.raises(UnsafeUrlError):
        downloader().download(url)


def test_a_site_that_is_down_is_a_source_error() -> None:
    guard = UrlGuard(rule=loopback, resolver=lambda host, port: ["127.0.0.1"], ports=None)
    with pytest.raises(SourceError, match="could not be reached"):
        ImageDownloader(guard, timeout_s=2).download("http://down.example:9/photo.jpg")


class _FakeDownloader:
    def __init__(self, outcome: DownloadedImage | Exception) -> None:
        self.outcome = outcome

    def download(self, url: str) -> DownloadedImage:
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def service(downloaded: DownloadedImage | Exception | None = None) -> TestClient:
    settings = CaptureSettings(capture_token=SecretStr(TOKEN))
    fetched = downloaded or DownloadedImage(
        "https://news.example/a.jpg", "https://cdn.example/a.jpg", "image/jpeg", PHOTO,
        datetime(2026, 12, 1, tzinfo=UTC),
    )  # fmt: skip
    app = create_capture_app(
        settings,
        capturer=object(),  # type: ignore[arg-type]  # pages are not used here
        inspector=LocalInspector(),
        downloader=_FakeDownloader(fetched),
    )
    return TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})


def remote(client: TestClient) -> RemoteImaging:
    return RemoteImaging(client)  # type: ignore[arg-type]  # a TestClient is an httpx.Client


def test_the_capture_service_inspects_exactly_as_this_process_would() -> None:
    with service() as client:
        report = remote(client).inspect(PHOTO)
    local = LocalInspector().inspect(PHOTO)
    assert report == local


def test_the_capture_service_downloads() -> None:
    with service() as client:
        got = remote(client).download("https://news.example/a.jpg")
    assert (got.final_url, got.data) == ("https://cdn.example/a.jpg", PHOTO)


@pytest.mark.parametrize(
    ("outcome", "error", "message"),
    [
        (InvalidInputError("https://x.example/a is not an image"), InvalidInputError, "not an"),
        (SourceError("image_download", "timed out"), SourceError, "502.*timed out"),
    ],
)
def test_download_failures_cross_the_service_intact(
    outcome: Exception, error: type[Exception], message: str
) -> None:
    with service(outcome) as client, pytest.raises(error, match=message):
        remote(client).download("https://x.example/a")


def test_the_service_refuses_what_is_not_an_image() -> None:
    with service() as client:
        with pytest.raises(InvalidInputError, match="accepted formats"):
            remote(client).inspect(b"just text, no picture")
        garbled = client.post(INSPECT_PATH, json={"data": "!!!!not base64"})
    assert garbled.status_code == 422
    assert "base64" in garbled.json()["detail"]


def test_the_service_wants_its_token() -> None:
    with service() as client:
        client.headers.pop("Authorization")
        for path, body in ((INSPECT_PATH, {"data": "AAAA"}), (DOWNLOAD_PATH, {"url": "x" * 9})):
            assert client.post(path, json=body).status_code == 401
        with pytest.raises(SourceError, match="401"):
            remote(client).inspect(PHOTO)


def answering(status: int, body: bytes) -> RemoteImaging:
    transport = httpx.MockTransport(lambda request: httpx.Response(status, content=body))
    return RemoteImaging(httpx.Client(transport=transport, base_url="http://capture"))


def tampered(**changes: object) -> bytes:
    answer = json.loads(InspectResult.of(LocalInspector().inspect(PHOTO)).model_dump_json())
    for path, value in changes.items():
        target = answer
        *parents, last = path.split("__")
        for parent in parents:
            target = target[parent]
        target[last] = value
    return json.dumps(answer).encode()


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        tampered(preview_png=base64.b64encode(b"GIF89a....").decode()),
        tampered(preview_png="***"),
        tampered(perceptual_hash="XYZ"),
        tampered(facts__format="BMP"),
        tampered(facts__gps={"lat": 95, "lon": 0}),
        tampered(facts__width=0),
        tampered(extra="field"),
    ],
)
def test_an_answer_that_does_not_check_out_is_refused(body: bytes) -> None:
    with pytest.raises(SourceError, match="unreadable answer"):
        answering(200, body).inspect(PHOTO)


def test_an_unreadable_download_answer_is_refused() -> None:
    result = DownloadResult.of(
        DownloadedImage("u" * 8, "u" * 8, "image/jpeg", PHOTO, datetime.now(UTC))
    )
    body = result.model_dump_json().replace('"image/jpeg"', '"text/html"').encode()
    with pytest.raises(SourceError, match="unreadable answer"):
        answering(200, body).download("u" * 8)


def test_an_oversized_or_failed_answer_is_a_source_error(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SourceError, match="answered 500: boom"):
        answering(500, b'{"detail": "boom"}').inspect(PHOTO)
    monkeypatch.setattr("vetlab.sources.imaging_client.MAX_RESPONSE_BYTES", 10)
    with pytest.raises(SourceError, match="more than the limit"):
        answering(200, b"x" * 11).inspect(PHOTO)


def test_an_unreachable_service_is_a_source_error() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client = httpx.Client(transport=httpx.MockTransport(refuse), base_url="http://capture")
    with pytest.raises(SourceError, match="unreachable"):
        RemoteImaging(client).download("https://news.example/a.jpg")


def test_a_report_survives_the_wire_without_its_optional_parts() -> None:
    report = LocalInspector().inspect(jpeg(make=None, model=None, taken=None))
    assert report.thumbnail is None
    assert report.thumbnail_png is None
    again: ImageReport = InspectResult.model_validate_json(
        InspectResult.of(report).model_dump_json()
    ).report()
    assert again == report
