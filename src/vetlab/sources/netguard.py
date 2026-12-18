"""Which addresses the server may connect to on an analyst's behalf.

A page capture makes this server fetch a URL a person typed, and the page then makes the
browser fetch more. Without a check that is server-side request forgery: a URL that points
at the database, the cloud metadata service or anything else on the internal network.
Every address a host name resolves to must pass the rule, and the port must be a web port.
"""

import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from vetlab.errors import InvalidInputError

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address
type AddressRule = Callable[[Address], bool]
type Resolver = Callable[[str, int], list[str]]

WEB_PORTS = frozenset({80, 443})


class UnsafeUrlError(InvalidInputError):
    """A URL or address the server will not open."""


def public(ip: Address) -> bool:
    return ip.is_global and not ip.is_multicast


def loopback(ip: Address) -> bool:
    """Only for the synthetic world, which runs on this machine."""
    return ip.is_loopback


def resolve(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as error:
        raise UnsafeUrlError(f"the host {host!r} does not resolve") from error
    return sorted({str(info[4][0]) for info in infos})


def parse_address(text: str) -> Address:
    ip = ipaddress.ip_address(text.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        return ip.ipv4_mapped
    return ip


@dataclass
class UrlGuard:
    rule: AddressRule = public
    resolver: Resolver = resolve
    ports: frozenset[int] | None = WEB_PORTS  # None: any port
    _addresses: dict[tuple[str, int], str] = field(default_factory=dict)

    def check(self, url: str) -> str:
        """The URL, normalised, or UnsafeUrlError saying why it is refused."""
        parts = urlsplit(url.strip())
        if parts.scheme not in ("http", "https"):
            raise UnsafeUrlError("only http and https addresses can be captured")
        if not parts.hostname:
            raise UnsafeUrlError("the address has no host")
        if parts.username or parts.password:
            raise UnsafeUrlError("addresses with credentials in them are refused")
        try:
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError as error:
            raise UnsafeUrlError("the address has an invalid port") from error
        self.address_for(parts.hostname, port)
        return parts.geturl()

    def address_for(self, host: str, port: int) -> str:
        """The address to connect to: every address the host resolves to must pass the rule,
        and the caller connects to the one returned, not to a fresh lookup."""
        if self.ports is not None and port not in self.ports:
            raise UnsafeUrlError(f"port {port} is not a web port")
        key = (host.lower().strip("[]"), port)
        if key not in self._addresses:
            try:
                addresses = [parse_address(a) for a in self.resolver(key[0], port)]
            except ValueError as error:
                raise UnsafeUrlError(
                    f"{host} resolved to something that is not an address"
                ) from error
            if not addresses or not all(self.rule(address) for address in addresses):
                raise UnsafeUrlError(f"{host} resolves to a non-public address")
            self._addresses[key] = str(addresses[0])
        return self._addresses[key]
