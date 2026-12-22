"""Looking up a username on platforms that publish an interface for it.

Each adapter asks one documented, public endpoint for one name and keeps the answer as
evidence, found or not:

  GitHub        GET https://api.github.com/users/{name}              404 when there is none
  GitLab        GET https://gitlab.com/api/v4/users?username={name}   an empty list
  Codeberg      GET https://codeberg.org/api/v1/users/{name}          404
  Bluesky       GET https://public.api.bsky.app/xrpc/app.bsky.actor.getProfile?actor=
                    {name}.bsky.social                                400 "Profile not found"
  Mastodon      GET https://mastodon.social/api/v1/accounts/lookup?acct={name}   404
  Hacker News   GET https://hacker-news.firebaseio.com/v0/user/{name}.json      null

Only the account's existence, its shown name and when it was created are read; whatever
else an answer holds stays in the evidence.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from vetlab.core.accounts import PLATFORMS, Account
from vetlab.errors import SourceError
from vetlab.sources.http import Fetched, HttpSource

MIN_INTERVAL_S = 1.0
GITHUB_URL = "https://api.github.com"
GITLAB_URL = "https://gitlab.com"
CODEBERG_URL = "https://codeberg.org"
BLUESKY_URL = "https://public.api.bsky.app"
MASTODON_URL = "https://mastodon.social"
HACKERNEWS_URL = "https://hacker-news.firebaseio.com"


@dataclass(frozen=True)
class Lookup:
    account: Account | None
    fetched: Fetched


class AccountSource(Protocol):
    platform: str

    def lookup(self, username: str) -> Lookup: ...


class _GitHubUser(BaseModel):
    model_config = ConfigDict(extra="ignore")
    login: str
    name: str | None = None
    created_at: str | None = None
    type: str = "User"


class _GitLabUser(BaseModel):
    model_config = ConfigDict(extra="ignore")
    username: str
    name: str | None = None


class _ForgejoUser(BaseModel):
    model_config = ConfigDict(extra="ignore")
    login: str
    full_name: str | None = None
    created: str | None = None


class _BlueskyProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    handle: str
    display_name: str | None = Field(default=None, alias="displayName")
    created_at: str | None = Field(default=None, alias="createdAt")


class _BlueskyError(BaseModel):
    model_config = ConfigDict(extra="ignore")
    error: str = ""
    message: str = ""


class _MastodonAccount(BaseModel):
    model_config = ConfigDict(extra="ignore")
    username: str
    display_name: str | None = None
    created_at: str | None = None


class _HackerNewsUser(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    created: int | None = None


_GITLAB_USERS = TypeAdapter(list[_GitLabUser])


class PlatformSource:
    platform = ""

    def __init__(self, http: HttpSource) -> None:
        self._http = http

    def lookup(self, username: str) -> Lookup:
        raise NotImplementedError

    def _account(
        self, username: str, display_name: str | None, created: str | None, kind: str = "user"
    ) -> Account:
        profile = PLATFORMS[self.platform].profile_url(username)
        name = (display_name or "").strip() or None
        return Account(self.platform, username, profile, name, _day(created), kind)

    def _read[T](self, read: Callable[[object], T], fetched: Fetched) -> T:
        try:
            return read(fetched.json(self.platform))
        except ValidationError as error:
            raise SourceError(
                self.platform,
                f"{fetched.url} has an unexpected shape: {error.error_count()} problems",
            ) from error


class GitHub(PlatformSource):
    platform = "github"

    def lookup(self, username: str) -> Lookup:
        fetched = self._http.get(f"/users/{quote(username, safe='')}")
        if fetched.status == 404:
            return Lookup(None, fetched)
        user = self._read(_GitHubUser.model_validate, fetched)
        kind = "organisation" if user.type == "Organization" else "user"
        return Lookup(self._account(user.login, user.name, user.created_at, kind), fetched)


class GitLab(PlatformSource):
    platform = "gitlab"

    def lookup(self, username: str) -> Lookup:
        fetched = self._http.get("/api/v4/users", {"username": username})
        users = self._read(_GITLAB_USERS.validate_python, fetched)
        if not users:
            return Lookup(None, fetched)
        return Lookup(self._account(users[0].username, users[0].name, None), fetched)


class Codeberg(PlatformSource):
    platform = "codeberg"

    def lookup(self, username: str) -> Lookup:
        fetched = self._http.get(f"/api/v1/users/{quote(username, safe='')}")
        if fetched.status == 404:
            return Lookup(None, fetched)
        user = self._read(_ForgejoUser.model_validate, fetched)
        return Lookup(self._account(user.login, user.full_name, user.created), fetched)


class Bluesky(PlatformSource):
    platform = "bluesky"
    _SUFFIX = ".bsky.social"

    def lookup(self, username: str) -> Lookup:
        fetched = self._http.get(
            "/xrpc/app.bsky.actor.getProfile",
            {"actor": f"{username}{self._SUFFIX}"},
            answers=frozenset({400}),
        )
        if fetched.status == 400:
            problem = self._read(_BlueskyError.model_validate, fetched)
            if "not found" in problem.message.lower():
                return Lookup(None, fetched)
            raise SourceError(
                self.platform, f"{fetched.url} refused the request: {problem.message}"
            )
        profile = self._read(_BlueskyProfile.model_validate, fetched)
        name = profile.handle.removesuffix(self._SUFFIX)
        return Lookup(self._account(name, profile.display_name, profile.created_at), fetched)


class Mastodon(PlatformSource):
    platform = "mastodon"

    def lookup(self, username: str) -> Lookup:
        fetched = self._http.get("/api/v1/accounts/lookup", {"acct": username})
        if fetched.status == 404:
            return Lookup(None, fetched)
        account = self._read(_MastodonAccount.model_validate, fetched)
        created = account.created_at
        return Lookup(self._account(account.username, account.display_name, created), fetched)


class HackerNews(PlatformSource):
    platform = "hackernews"

    def lookup(self, username: str) -> Lookup:
        fetched = self._http.get(f"/v0/user/{quote(username, safe='')}.json")
        if fetched.status == 404 or fetched.body.strip() == b"null":
            return Lookup(None, fetched)
        user = self._read(_HackerNewsUser.model_validate, fetched)
        created = datetime.fromtimestamp(user.created, UTC).isoformat() if user.created else None
        return Lookup(self._account(user.id, None, created), fetched)


def _day(text: str | None) -> str | None:
    """The date part of an ISO timestamp, or None for anything else."""
    if not text or len(text) < 10:
        return None
    try:
        return datetime.fromisoformat(text[:10]).date().isoformat()
    except ValueError:
        return None
