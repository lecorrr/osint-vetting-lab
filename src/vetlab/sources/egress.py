"""A forward proxy on loopback that every request of the capture browser goes through.

Checking a URL before the browser opens it is not enough: the browser follows redirects
and loads subresources on its own, and a host name can resolve to a public address when
checked and to a private one when connected. The proxy resolves each host itself, checks
the address with the guard and connects to that same address, so the check and the
connection cannot disagree. HTTPS passes as an opaque CONNECT tunnel; the browser still
verifies the certificate against the host name.
"""

import select
import socket
import socketserver
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from urllib.parse import urlsplit

from vetlab.errors import InvalidInputError
from vetlab.sources.netguard import UrlGuard

MAX_HEAD_BYTES = 64 * 1024
CONNECT_TIMEOUT_S = 10.0
IDLE_TIMEOUT_S = 30.0
BLOCKED_HEADER = "X-Vetlab-Egress"
_HOP_BY_HOP = ("proxy-", "connection:", "keep-alive:")


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, guard: UrlGuard) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.guard = guard
        self.blocked: list[str] = []
        self.lock = threading.Lock()

    def address_for(self, host: str, port: int, shown: str) -> str | None:
        with self.lock:
            try:
                return self.guard.address_for(host, port)
            except InvalidInputError:
                if len(self.blocked) < 50:
                    self.blocked.append(shown[:300])
                return None


class _Handler(socketserver.BaseRequestHandler):
    server: _Server

    def handle(self) -> None:
        client: socket.socket = self.request
        client.settimeout(IDLE_TIMEOUT_S)
        try:
            head, rest = _read_head(client)
        except (OSError, ValueError):
            return
        lines = head.decode("latin-1").split("\r\n")
        try:
            method, target, version = lines[0].split(" ", 2)
        except ValueError:
            _answer(client, 400)
            return
        if method == "CONNECT":
            self._tunnel(client, target, rest)
        else:
            self._forward(client, method, target, version, lines[1:], rest)

    def _tunnel(self, client: socket.socket, target: str, rest: bytes) -> None:
        host, _, port_text = target.rpartition(":")
        if not host or not port_text.isdigit():
            _answer(client, 400)
            return
        upstream = self._connect(client, host, int(port_text), target)
        if upstream is None:
            return
        with upstream:
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            _pipe(client, upstream, rest)

    def _forward(
        self,
        client: socket.socket,
        method: str,
        target: str,
        version: str,
        headers: list[str],
        rest: bytes,
    ) -> None:
        parts = urlsplit(target)
        try:
            port = parts.port or 80
        except ValueError:
            port = -1
        if parts.scheme != "http" or not parts.hostname or port < 0:
            _answer(client, 400)
            return
        upstream = self._connect(client, parts.hostname, port, target)
        if upstream is None:
            return
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        kept = [h for h in headers if h and not h.lower().startswith(_HOP_BY_HOP)]
        head = f"{method} {path} {version}\r\n" + "".join(f"{h}\r\n" for h in kept)
        with upstream:
            upstream.sendall((head + "Connection: close\r\n\r\n").encode("latin-1") + rest)
            _pipe(client, upstream, b"")

    def _connect(
        self, client: socket.socket, host: str, port: int, shown: str
    ) -> socket.socket | None:
        address = self.server.address_for(host, port, shown)
        if address is None:
            _answer(client, 403)
            return None
        try:
            return socket.create_connection((address, port), timeout=CONNECT_TIMEOUT_S)
        except OSError:
            _answer(client, 502)
            return None


def refusal(header: str, target: str) -> str:
    """What the proxy's own answer, marked with BLOCKED_HEADER, means for a request."""
    if header == "502":
        return f"{target} could not be reached"
    if header == "400":
        return f"{target} led to a request the egress guard cannot read"
    return f"{target} led to an address that is not allowed"


def _read_head(client: socket.socket) -> tuple[bytes, bytes]:
    data = bytearray()
    while b"\r\n\r\n" not in data:
        chunk = client.recv(4096)
        if not chunk:
            raise ValueError("the client closed before sending a request")
        data.extend(chunk)
        if len(data) > MAX_HEAD_BYTES:
            raise ValueError("the request head is too long")
    head, _, rest = bytes(data).partition(b"\r\n\r\n")
    return head, rest


def _answer(client: socket.socket, status: int) -> None:
    """An answer of the proxy's own, marked so the capture can tell it from the site's."""
    reason = {400: "Bad Request", 403: "Forbidden", 502: "Bad Gateway"}[status]
    body = f"{reason}: refused by the capture's egress guard\n"
    with suppress(OSError):  # the browser may already have given up on the connection
        client.sendall(
            f"HTTP/1.1 {status} {reason}\r\n{BLOCKED_HEADER}: {status}\r\n"
            f"Content-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
            f"Connection: close\r\n\r\n{body}".encode("latin-1")
        )


def _pipe(client: socket.socket, upstream: socket.socket, first: bytes) -> None:
    """Copy both ways until one side closes or both stay silent for the idle timeout."""
    if first:
        upstream.sendall(first)
    sockets = [client, upstream]
    while True:
        readable, _, _ = select.select(sockets, [], [], IDLE_TIMEOUT_S)
        if not readable:
            return
        for source in readable:
            try:
                data = source.recv(65536)
            except OSError:
                return
            if not data:
                return
            (upstream if source is client else client).sendall(data)


@contextmanager
def egress_proxy(guard: UrlGuard) -> Iterator[tuple[str, list[str]]]:
    """The proxy's address and the list it fills with refused targets, while the block runs."""
    server = _Server(guard)
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.05},
        name="egress-proxy",
        daemon=True,
    )
    thread.start()
    try:
        port = int(server.server_address[1])
        yield f"http://127.0.0.1:{port}", server.blocked
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
