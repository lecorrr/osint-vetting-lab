import ipaddress
import socket
import threading
from collections.abc import Iterator

import pytest

from vetlab.sources.egress import BLOCKED_HEADER, egress_proxy
from vetlab.sources.netguard import UnsafeUrlError, UrlGuard, loopback, public, resolve


def fixed(table: dict[str, list[str]]) -> UrlGuard:
    calls: list[str] = []

    def resolver(host: str, port: int) -> list[str]:
        calls.append(host)
        return table.get(host, [])

    guard = UrlGuard(resolver=resolver)
    guard.calls = calls  # type: ignore[attr-defined]  # for the assertions below
    return guard


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("file:///etc/passwd", "only http and https"),
        ("javascript:alert(1)", "only http and https"),
        ("http://user:secret@site.example/", "credentials"),
        ("http://site.example:8080/", "port 8080"),
        ("http://intranet.example/", "non-public"),
        ("http://metadata.example/", "non-public"),
        ("http://mixed.example/", "non-public"),
        ("http://mapped.example/", "non-public"),
        ("http:///nohost", "no host"),
        ("http://site.example:99999/", "invalid port"),
    ],
)
def test_unsafe_addresses_are_refused_with_the_reason(url: str, message: str) -> None:
    guard = fixed(
        {
            "site.example": ["93.184.216.34"],
            "intranet.example": ["10.1.2.3"],
            "metadata.example": ["169.254.169.254"],
            "mixed.example": ["93.184.216.34", "192.168.0.1"],
            "mapped.example": ["::ffff:127.0.0.1"],
        }
    )
    with pytest.raises(UnsafeUrlError, match=message):
        guard.check(url)


def test_a_public_address_passes_and_is_resolved_once() -> None:
    guard = fixed({"site.example": ["93.184.216.34", "2606:2800:220:1::1"]})
    assert guard.check("https://site.example/page?a=1") == "https://site.example/page?a=1"
    assert guard.address_for("site.example", 443) == "93.184.216.34"  # the first answer
    assert guard.calls == ["site.example"]  # type: ignore[attr-defined]
    with pytest.raises(UnsafeUrlError):
        guard.check("http://nowhere.example/")


def test_the_rules_say_what_an_address_may_be() -> None:
    assert public(ipaddress.ip_address("8.8.8.8"))
    assert not public(ipaddress.ip_address("127.0.0.1"))
    assert not public(ipaddress.ip_address("224.0.0.1"))
    assert loopback(ipaddress.ip_address("127.0.0.1"))
    assert not loopback(ipaddress.ip_address("10.0.0.1"))


def test_a_host_that_does_not_resolve_is_refused() -> None:
    with pytest.raises(UnsafeUrlError, match="does not resolve"):
        resolve("does-not-exist.invalid", 80)
    assert resolve("127.0.0.1", 80) == ["127.0.0.1"]


# The egress proxy


@pytest.fixture
def upstream() -> Iterator[tuple[int, list[bytes]]]:
    """A server that records each request's head and answers with a fixed body."""
    seen: list[bytes] = []
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(0.05)
    stop = threading.Event()

    def serve() -> None:
        while not stop.is_set():
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with connection:
                data = connection.recv(65536)
                seen.append(data)
                connection.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello"
                )

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    yield listener.getsockname()[1], seen
    stop.set()
    thread.join(timeout=5)
    listener.close()


def loopback_guard() -> UrlGuard:
    table = {"127.0.0.1": ["127.0.0.1"], "site.example": ["127.0.0.1"], "lan.example": ["10.9.9.9"]}
    return UrlGuard(rule=loopback, resolver=lambda host, port: table.get(host, []), ports=None)


def proxy_request(proxy: str, request: bytes) -> bytes:
    host, port = proxy.removeprefix("http://").split(":")
    with socket.create_connection((host, int(port)), timeout=5) as client:
        client.sendall(request)
        chunks = []
        while chunk := client.recv(65536):
            chunks.append(chunk)
            if request.startswith(b"CONNECT") and b"\r\n\r\n" in b"".join(chunks):
                break
        return b"".join(chunks)


def test_plain_http_is_forwarded_to_the_checked_address(
    upstream: tuple[int, list[bytes]],
) -> None:
    port, seen = upstream
    with egress_proxy(loopback_guard()) as (proxy, blocked):
        answer = proxy_request(
            proxy,
            f"GET http://site.example:{port}/news?id=1 HTTP/1.1\r\nHost: site.example:{port}\r\n"
            "Proxy-Connection: keep-alive\r\n\r\n".encode(),
        )
    assert answer.endswith(b"hello")
    assert seen[0].startswith(b"GET /news?id=1 HTTP/1.1\r\n")
    assert b"Proxy-Connection" not in seen[0]
    assert b"Connection: close" in seen[0]
    assert blocked == []


def test_a_tunnel_opens_to_an_allowed_address(upstream: tuple[int, list[bytes]]) -> None:
    port, seen = upstream
    with egress_proxy(loopback_guard()) as (proxy, _):
        host, proxy_port = proxy.removeprefix("http://").split(":")
        with socket.create_connection((host, int(proxy_port)), timeout=5) as client:
            client.sendall(f"CONNECT 127.0.0.1:{port} HTTP/1.1\r\n\r\n".encode())
            assert client.recv(1024).startswith(b"HTTP/1.1 200 Connection Established")
            client.sendall(b"GET /inside HTTP/1.1\r\n\r\n")
            assert client.recv(1024).endswith(b"hello")
    assert seen[0].startswith(b"GET /inside")


@pytest.mark.parametrize(
    "request_line",
    [
        "CONNECT lan.example:443 HTTP/1.1",
        "GET http://lan.example/secret HTTP/1.1",
        "GET http://unknown.example/ HTTP/1.1",
    ],
)
def test_private_and_unknown_hosts_are_refused_and_recorded(request_line: str) -> None:
    with egress_proxy(loopback_guard()) as (proxy, blocked):
        answer = proxy_request(proxy, f"{request_line}\r\nHost: x\r\n\r\n".encode())
    assert answer.startswith(b"HTTP/1.1 403 Forbidden")
    assert BLOCKED_HEADER.encode() in answer
    assert len(blocked) == 1


@pytest.mark.parametrize(
    "request_text",
    [
        "NONSENSE\r\n\r\n",
        "CONNECT nohostport HTTP/1.1\r\n\r\n",
        "GET https://site.example/ HTTP/1.1\r\n\r\n",
        "GET http://site.example:notaport/ HTTP/1.1\r\n\r\n",
    ],
)
def test_malformed_requests_get_a_bad_request(request_text: str) -> None:
    with egress_proxy(loopback_guard()) as (proxy, _):
        assert proxy_request(proxy, request_text.encode()).startswith(b"HTTP/1.1 400")


def test_an_unreachable_upstream_gets_a_bad_gateway() -> None:
    closed = socket.create_server(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()
    with egress_proxy(loopback_guard()) as (proxy, _):
        answer = proxy_request(proxy, f"GET http://127.0.0.1:{port}/ HTTP/1.1\r\n\r\n".encode())
    assert answer.startswith(b"HTTP/1.1 502")
