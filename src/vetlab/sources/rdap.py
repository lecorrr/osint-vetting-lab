"""RDAP: a domain registry's own record of a domain.

IANA's bootstrap file says which RDAP server answers for each top-level domain (RFC 9224);
the answers follow RFC 9083. Registries redact contact details for privacy and they are
not read here: the registration date, the registrar, the status and the name servers are
what a vetting needs. A name the registry does not hold is answered with 404, so a name
under a registered domain ("shop.example.com") is asked again without its first label.
"""

from collections.abc import Callable, Sequence
from datetime import date
from typing import Any
from urllib.parse import quote, urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from vetlab.core.websites import Registration, registry_names
from vetlab.errors import SourceError
from vetlab.sources.http import Fetched, HttpSource

SOURCE = "rdap"
BOOTSTRAP_URL = "https://data.iana.org/rdap/dns.json"
MIN_INTERVAL_S = 1.0
_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})


class _Bootstrap(BaseModel):
    model_config = ConfigDict(extra="ignore")
    services: list[tuple[list[str], list[str]]]


class _Event(BaseModel):
    model_config = ConfigDict(extra="ignore")
    action: str = Field(alias="eventAction")
    date: str = Field(alias="eventDate")


class _Entity(BaseModel):
    model_config = ConfigDict(extra="ignore")
    roles: list[str] = []
    vcard: list[Any] | None = Field(default=None, alias="vcardArray")


class _Nameserver(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str | None = Field(default=None, alias="ldhName")


class _Domain(BaseModel):
    model_config = ConfigDict(extra="ignore")
    object_class: str = Field(alias="objectClassName")
    name: str | None = Field(default=None, alias="ldhName")
    status: list[str] = []
    events: list[_Event] = []
    entities: list[_Entity] = []
    nameservers: list[_Nameserver] = []


def usable_server(url: str) -> bool:
    """RDAP servers are reached over HTTPS; plain HTTP only on this machine, where the
    synthetic world serves its own registry."""
    parts = urlsplit(url)
    return parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in _LOOPBACK)


class Rdap:
    source = SOURCE

    def __init__(
        self,
        http: HttpSource,
        *,
        bootstrap_url: str = BOOTSTRAP_URL,
        usable: Callable[[str], bool] = usable_server,
    ) -> None:
        self._http = http
        self._bootstrap_url = bootstrap_url
        self._usable = usable
        self._servers: dict[str, str] | None = None

    def servers(self) -> dict[str, str]:
        """The RDAP base URL for each top-level domain, read once per process."""
        if self._servers is None:
            fetched = self._http.get(self._bootstrap_url)
            if fetched.status != 200:
                raise SourceError(SOURCE, f"the bootstrap file answered HTTP {fetched.status}")
            bootstrap = _parse(_Bootstrap, fetched)
            servers: dict[str, str] = {}
            for tlds, urls in bootstrap.services:
                base = next((url for url in urls if self._usable(url)), None)
                if base is not None:
                    servers.update({tld.lower(): base.rstrip("/") + "/" for tld in tlds})
            self._servers = servers
        return self._servers

    def lookup(self, domain: str) -> tuple[Registration, Fetched] | None:
        """The registry's record, or None when no RDAP server serves the top-level domain.
        A domain no registry holds comes back with found=False."""
        base = self.servers().get(domain.rsplit(".", 1)[-1])
        if base is None:
            return None
        names = registry_names(domain)
        for name in names:
            fetched = self._http.get(f"{base}domain/{quote(name)}")
            if fetched.status != 404:
                return _registration(_parse(_Domain, fetched), name), fetched
        # Every name was answered 404; the last answer, for the shortest, is the evidence.
        return Registration(False, names[-1]), fetched


def _registration(record: _Domain, name: str) -> Registration:
    if record.object_class != "domain":
        raise SourceError(SOURCE, f"the answer for {name} is not a domain")
    events = {event.action: _day(event.date) for event in record.events}
    return Registration(
        found=True,
        domain=(record.name or name).lower(),
        registered_on=events.get("registration"),
        expires_on=events.get("expiration"),
        changed_on=events.get("last changed"),
        registrar=_registrar(record.entities),
        statuses=tuple(record.status),
        nameservers=tuple(sorted({ns.name.lower() for ns in record.nameservers if ns.name})),
    )


def _registrar(entities: Sequence[_Entity]) -> str | None:
    """The registrar's name from its vCard ("fn"), as RFC 9083 carries it."""
    for entity in entities:
        if "registrar" not in entity.roles or not entity.vcard or len(entity.vcard) < 2:
            continue
        properties = entity.vcard[1] if isinstance(entity.vcard[1], list) else []
        for item in properties:
            if isinstance(item, list) and len(item) >= 4 and item[0] == "fn":
                return str(item[3]) or None
    return None


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _parse[M: BaseModel](model: type[M], fetched: Fetched) -> M:
    try:
        return model.model_validate(fetched.json(SOURCE))
    except ValidationError as error:
        raise SourceError(
            SOURCE, f"{fetched.url} has an unexpected shape: {error.error_count()} problems"
        ) from error
