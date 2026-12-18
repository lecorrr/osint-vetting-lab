import http.server
import socketserver
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import cast

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from tests.conftest import browser_path
from vetlab.capture_service import CaptureSettings, browser_capturer, create_capture_app
from vetlab.errors import InvalidInputError, SourceError
from vetlab.sources.capture import BrowserCapturer, PageCapture
from vetlab.sources.capture_client import CaptureResult, RemoteCapturer
from vetlab.sources.netguard import UnsafeUrlError, UrlGuard

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
TOKEN = "t" * 32


class _Site(http.server.BaseHTTPRequestHandler):
    seen: list[str]
    port: int

    def log_message(self, *args: object) -> None:  # keep test output quiet
        pass

    def do_GET(self) -> None:
        self.seen.append(f"{self.headers.get('Host', '').split(':')[0]}{self.path}")
        if self.path.startswith("/redirect-"):
            scheme = "https" if self.path == "/redirect-tls" else "http"
            self.send_response(302)
            self.send_header("Location", f"{scheme}://lan.example:{self.port}/secret")
            self.end_headers()
            return
        if self.path in ("/hang.png", "/never"):
            time.sleep(4)
            self._send(200, "text/plain", b"late")
            return
        if self.path == "/slow":
            self._send(
                200,
                "text/html",
                b"<html><body><p>Partly here</p><img src='/hang.png'></body></html>",
            )
            return
        if self.path == "/page":
            body = (
                "<!DOCTYPE html><html><head><title>Публічний   профіль</title></head><body>"
                "<h1>Профіль</h1><p>Відкрита сторінка.</p>"
                f"<img src='http://lan.example:{self.port}/tracker.png'>"
                f"<img src='/logo.png'></body></html>"
            )
            self._send(200, "text/html; charset=utf-8", body.encode())
            return
        if self.path == "/tall":
            self._send(
                200, "text/html", b"<html><body><div style='height:20000px'>x</div></body></html>"
            )
            return
        self._send(200, "text/plain", b"secret" if "secret" in self.path else b"ok")

    def _send(self, status: int, kind: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True  # slow handlers must not hold up the end of the tests


@pytest.fixture(scope="module")
def site() -> Iterator[tuple[int, list[str]]]:
    seen: list[str] = []
    server = _Server(("127.0.0.1", 0), _Site)
    port = server.server_address[1]
    _Site.seen, _Site.port = seen, port
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.start()
    yield port, seen
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def guard() -> UrlGuard:
    """site.example is this test server; lan.example stands for an internal address."""
    table = {"site.example": ["127.0.0.1"], "lan.example": ["10.20.30.40"]}

    def rule(ip: object) -> bool:
        return str(ip) == "127.0.0.1"

    return UrlGuard(rule=rule, resolver=lambda host, port: table.get(host, []), ports=None)


@pytest.fixture(scope="module")
def capturer() -> BrowserCapturer:
    return BrowserCapturer(guard(), executable_path=browser_path(), sandbox=False, timeout_s=15)


def test_a_page_is_saved_with_its_title_screenshot_and_html(
    capturer: BrowserCapturer, site: tuple[int, list[str]]
) -> None:
    port, seen = site
    page = capturer.capture(f"http://site.example:{port}/page")
    assert page.status == 200
    assert page.title == "Публічний профіль"
    assert page.screenshot_png.startswith(b"\x89PNG")
    assert "Відкрита сторінка." in page.html.decode()
    assert page.final_url == f"http://site.example:{port}/page"
    assert (page.complete, page.truncated) == (True, False)
    assert page.blocked == (f"http://lan.example:{port}/tracker.png",)
    assert "lan.example/tracker.png" not in seen
    assert "site.example/logo.png" in seen


@pytest.mark.parametrize("path", ["/redirect-plain", "/redirect-tls"])
def test_a_redirect_into_the_internal_network_is_refused_before_it_is_followed(
    capturer: BrowserCapturer, site: tuple[int, list[str]], path: str
) -> None:
    port, seen = site
    with pytest.raises(SourceError, match="not allowed"):
        capturer.capture(f"http://site.example:{port}{path}")
    assert f"site.example{path}" in seen
    assert not any(seen_path.endswith("/secret") for seen_path in seen)


def test_a_page_that_never_finishes_is_saved_as_incomplete(site: tuple[int, list[str]]) -> None:
    impatient = BrowserCapturer(guard(), executable_path=browser_path(), sandbox=False, timeout_s=2)
    page = impatient.capture(f"http://site.example:{site[0]}/slow")
    assert page.complete is False
    assert "Partly here" in page.html.decode()
    with pytest.raises(SourceError, match="did not load"):
        impatient.capture(f"http://site.example:{site[0]}/never")


def test_an_unsafe_address_is_refused_before_the_browser_starts(capturer: BrowserCapturer) -> None:
    with pytest.raises(UnsafeUrlError):
        capturer.capture("http://lan.example/")


def test_a_very_tall_page_is_cut_and_says_so(
    capturer: BrowserCapturer, site: tuple[int, list[str]]
) -> None:
    page = capturer.capture(f"http://site.example:{site[0]}/tall")
    assert page.truncated


def test_a_browser_that_will_not_start_is_a_source_error() -> None:
    broken = BrowserCapturer(guard(), executable_path="/nonexistent/chrome", sandbox=False)
    with pytest.raises(SourceError, match="could not capture"):
        broken.capture("http://site.example:80/")


# The capture service and its client


class _Fixed:
    def __init__(self, outcome: PageCapture | Exception) -> None:
        self.outcome = outcome

    def capture(self, url: str) -> PageCapture:
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def page(url: str = "https://site.example/") -> PageCapture:
    return PageCapture(
        url,
        url,
        200,
        "Title",
        PNG,
        b"<html></html>",
        datetime(2026, 12, 18, tzinfo=UTC),
        True,
        False,
        ("https://lan.example/x",),
    )


def service(outcome: PageCapture | Exception) -> TestClient:
    settings = CaptureSettings(capture_token=SecretStr(TOKEN))
    return TestClient(create_capture_app(settings, _Fixed(outcome)))


def test_the_service_wants_its_token() -> None:
    with service(page()) as client:
        assert client.post("/v1/capture", json={"url": "https://site.example/"}).status_code == 401
        wrong = {"Authorization": "Bearer " + "x" * 32}
        response = client.post("/v1/capture", json={"url": "https://site.example/"}, headers=wrong)
        assert response.status_code == 401
        assert client.get("/health/live").json()["status"] == "ok"


@pytest.mark.parametrize(
    ("outcome", "status"),
    [
        (UnsafeUrlError("lan.example resolves to a non-public address"), 422),
        (SourceError("web_capture", "timed out"), 502),
    ],
)
def test_the_service_maps_refusals_and_failures(outcome: Exception, status: int) -> None:
    with service(outcome) as client:
        response = client.post(
            "/v1/capture",
            json={"url": "https://site.example/"},
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
    assert response.status_code == status


def test_the_client_gets_back_exactly_what_the_service_captured() -> None:
    with service(page()) as client:
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        # The test client speaks httpx's interface, which is all RemoteCapturer uses.
        result = RemoteCapturer(cast("httpx.Client", client)).capture("https://site.example/")
    assert result == page()


@pytest.mark.parametrize(
    ("status", "body", "error", "message"),
    [
        (422, {"detail": "a non-public address"}, InvalidInputError, "non-public"),
        (502, {"detail": "timed out"}, SourceError, "502: timed out"),
        (500, "plain failure", SourceError, "plain failure"),
        (200, {"unexpected": True}, SourceError, "unreadable"),
    ],
)
def test_the_client_turns_service_answers_into_errors(
    status: int, body: object, error: type[Exception], message: str
) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if isinstance(body, str):
            return httpx.Response(status, text=body)
        return httpx.Response(status, json=body)

    with (
        httpx.Client(transport=httpx.MockTransport(answer), base_url="http://capture") as client,
        pytest.raises(error, match=message),
    ):
        RemoteCapturer(client).capture("https://site.example/")


def test_an_unreachable_service_is_a_source_error() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with (
        httpx.Client(transport=httpx.MockTransport(refuse), base_url="http://capture") as client,
        pytest.raises(SourceError, match="unreachable"),
    ):
        RemoteCapturer(client).capture("https://site.example/")


def test_results_round_trip_through_the_wire_format() -> None:
    assert CaptureResult.of(page()).capture() == page()


def test_the_service_builds_a_browser_capturer_from_its_settings() -> None:
    settings = CaptureSettings(capture_token=SecretStr(TOKEN), browser_sandbox=False)
    assert isinstance(browser_capturer(settings), BrowserCapturer)
    with pytest.raises(ValueError, match="at least 24"):
        CaptureSettings(capture_token=SecretStr("short"))
