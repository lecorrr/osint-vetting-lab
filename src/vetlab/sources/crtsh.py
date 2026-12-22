"""crt.sh: certificates issued for a domain, from the public certificate transparency logs.

Certificate authorities publish every certificate they issue to append-only logs; crt.sh,
run by Sectigo, indexes them. A certificate shows that someone controlling the domain asked
for it on that day, and its names show which host names were in use. crt.sh is a shared,
often busy community service: it is asked once per domain, slowly, and a busy answer is
recorded as a failed source rather than retried for long.

The JSON answer is one row per logged entry, so a certificate and its precertificate are
two rows with the same issuer and serial number; they are counted once.
"""

import re
from collections.abc import Sequence
from datetime import date

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from vetlab.core.websites import MAX_NAMES, Certificates
from vetlab.errors import SourceError
from vetlab.sources.http import Fetched, HttpSource

SOURCE = "crtsh"
BASE_URL = "https://crt.sh"
MIN_INTERVAL_S = 5.0
_ORGANISATION = re.compile(r'(?:^|,\s*)O=(?:"([^"]*)"|([^,]+))')


class _Entry(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: int
    issuer_ca_id: int | None = None
    issuer_name: str = ""
    name_value: str = ""
    not_before: str
    serial_number: str | None = None


_ENTRIES = TypeAdapter(list[_Entry])


class CrtSh:
    source = SOURCE

    def __init__(self, http: HttpSource) -> None:
        self._http = http

    def search(self, domain: str) -> tuple[Certificates, Fetched]:
        fetched = self._http.get("/", {"q": domain, "output": "json"})
        if fetched.status == 404:
            raise SourceError(SOURCE, f"{fetched.url} answered HTTP 404")
        try:
            entries = _ENTRIES.validate_python(fetched.json(SOURCE))
        except ValidationError as error:
            raise SourceError(
                SOURCE, f"{fetched.url} has an unexpected shape: {error.error_count()} problems"
            ) from error
        return summarise(domain, entries), fetched


def summarise(domain: str, entries: Sequence[_Entry]) -> Certificates:
    unique = {
        (entry.issuer_ca_id, entry.serial_number or str(entry.id)): entry for entry in entries
    }
    days = sorted(day for entry in unique.values() if (day := _day(entry.not_before)))
    names = {
        name
        for entry in unique.values()
        for line in entry.name_value.splitlines()
        if (name := line.strip().lower()) and _under(name, domain)
    }
    issuers = {
        organisation
        for entry in unique.values()
        if (organisation := _organisation(entry.issuer_name))
    }
    return Certificates(
        count=len(unique),
        first_issued_on=days[0] if days else None,
        last_issued_on=days[-1] if days else None,
        names=tuple(sorted(names))[:MAX_NAMES],
        issuers=tuple(sorted(issuers)),
    )


def _under(name: str, domain: str) -> bool:
    bare = name.removeprefix("*.")
    return bare == domain or bare.endswith(f".{domain}")


def _organisation(issuer: str) -> str | None:
    found = _ORGANISATION.search(issuer)
    if not found:
        return None
    return (found.group(1) or found.group(2) or "").strip() or None


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None
