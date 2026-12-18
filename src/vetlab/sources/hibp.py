"""Have I Been Pwned, API v3: whether an email address appears in a known data breach.

This is the lawful way to answer the question that dark-web searching tries to answer:
has the candidate's data leaked, and could it be used against them or the employer. Only
addresses the candidate declared are checked, with consent. The key is paid; it travels in
the hibp-api-key header. Sensitive and retired breaches are never returned by the API. The
free test key 00000000000000000000000000000000 answers for the test accounts on
hibp-integration-tests.com only; the contract tests use it.
"""

from dataclasses import dataclass
from datetime import date
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from vetlab.errors import InvalidInputError, SourceError
from vetlab.sources.http import Fetched, HttpSource

SOURCE = "hibp"
BASE_URL = "https://haveibeenpwned.com"
MIN_INTERVAL_S = 6.5  # the smallest subscription allows 10 requests a minute


class _Breach(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = Field(alias="Name")
    title: str = Field(alias="Title")
    domain: str = Field(default="", alias="Domain")
    breach_date: date | None = Field(default=None, alias="BreachDate")
    pwn_count: int = Field(default=0, alias="PwnCount")
    data_classes: list[str] = Field(default_factory=list, alias="DataClasses")
    is_verified: bool = Field(default=False, alias="IsVerified")
    is_fabricated: bool = Field(default=False, alias="IsFabricated")
    is_spam_list: bool = Field(default=False, alias="IsSpamList")
    is_malware: bool = Field(default=False, alias="IsMalware")


@dataclass(frozen=True)
class Breach:
    name: str
    title: str
    domain: str
    breach_date: date | None
    pwn_count: int
    data_classes: tuple[str, ...]
    verified: bool
    fabricated: bool
    spam_list: bool
    malware: bool


def check_email(text: str) -> str:
    """A plausible address, lower-cased; not a full RFC 5322 check."""
    email = text.strip().lower()
    local, _, domain = email.partition("@")
    if not local or "." not in domain or any(c.isspace() for c in email) or len(email) > 254:
        raise InvalidInputError(f"{text!r} is not an email address")
    return email


class Hibp:
    source = SOURCE

    def __init__(self, http: HttpSource) -> None:
        self._http = http

    def breaches(self, email: str) -> tuple[list[Breach], Fetched]:
        """The breaches the address appears in; an empty list when it appears in none."""
        address = check_email(email)
        fetched = self._http.get(
            f"/api/v3/breachedaccount/{quote(address, safe='')}", {"truncateResponse": "false"}
        )
        if fetched.status == 404:
            return [], fetched
        try:
            rows = fetched.json(SOURCE)
            if not isinstance(rows, list):
                raise SourceError(SOURCE, f"{fetched.url} did not return a list")
            found = [_Breach.model_validate(row) for row in rows]
        except ValidationError as error:
            raise SourceError(
                SOURCE, f"{fetched.url} has an unexpected shape: {error.error_count()} problems"
            ) from error
        breaches = [
            Breach(
                b.name,
                b.title,
                b.domain,
                b.breach_date,
                b.pwn_count,
                tuple(b.data_classes),
                b.is_verified,
                b.is_fabricated,
                b.is_spam_list,
                b.is_malware,
            )
            for b in found
        ]
        return sorted(breaches, key=lambda b: (b.breach_date or date.min, b.name)), fetched
