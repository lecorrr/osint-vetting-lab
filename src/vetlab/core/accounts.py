"""Where a username can be looked up, and how much an account found under it says about
the candidate.

Only platforms with an official public interface for looking up a user are checked by the
program: GitHub, GitLab, Codeberg, Bluesky, Mastodon (mastodon.social) and Hacker News.
For the rest the program gives the profile address and the analyst opens it; their terms
do not allow automated lookups, or they offer no interface for it. Services of companies
under Ukrainian sanctions (VK, OK and the other Mail.ru services) are left out altogether,
as Yandex is from image search.

An account under the same name proves little by itself: anyone may have taken the name on
a platform. The candidate's own declaration and the name shown on the account decide how
far it is likely to be theirs, and the analyst decides whether it is.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from vetlab.core.matching import match_person
from vetlab.core.model import (
    Band,
    MatchAssessment,
    PersonQuery,
    PersonRecord,
    Reason,
    ReasonCode,
)
from vetlab.errors import InvalidInputError

MAX_USERNAME_LENGTH = 64
_USERNAME = re.compile(r"^[A-Za-z0-9._-]+$")
_SCORES = {Band.STRONG: 0.95, Band.POSSIBLE: 0.7, Band.WEAK: 0.4}


@dataclass(frozen=True)
class Platform:
    id: str
    label: str
    profile: str  # the public profile address, with {username}
    username: re.Pattern[str]  # names the platform allows
    checked: bool  # looked up through the platform's own interface during screening
    hosts: tuple[str, ...]  # where profile addresses live, for reading declared profiles
    path: re.Pattern[str]  # the profile path on those hosts; group 1 is the username
    case_sensitive: bool = False

    def allows(self, username: str) -> bool:
        return bool(self.username.fullmatch(username))

    def profile_url(self, username: str) -> str:
        return self.profile.format(username=quote(username, safe=""))


def _platform(
    id: str,
    label: str,
    profile: str,
    username: str,
    checked: bool,
    hosts: tuple[str, ...],
    path: str,
    *,
    case_sensitive: bool = False,
) -> Platform:
    return Platform(
        id,
        label,
        profile,
        re.compile(username),
        checked,
        hosts,
        re.compile(path),
        case_sensitive,
    )


PLATFORMS: Mapping[str, Platform] = {
    platform.id: platform
    for platform in (
        _platform(
            "github",
            "GitHub",
            "https://github.com/{username}",
            r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}",
            True,
            ("github.com", "www.github.com"),
            r"/([^/]+)/?",
        ),
        _platform(
            "gitlab",
            "GitLab",
            "https://gitlab.com/{username}",
            r"[A-Za-z0-9_][A-Za-z0-9_.-]{1,254}(?<![.])(?<!\.git)(?<!\.atom)",
            True,
            ("gitlab.com", "www.gitlab.com"),
            r"/([^/]+)/?",
        ),
        _platform(
            "codeberg",
            "Codeberg",
            "https://codeberg.org/{username}",
            r"[A-Za-z0-9](?:[A-Za-z0-9_.-]{0,38}[A-Za-z0-9])?",
            True,
            ("codeberg.org",),
            r"/([^/]+)/?",
        ),
        _platform(
            "bluesky",
            "Bluesky",
            "https://bsky.app/profile/{username}.bsky.social",
            r"[A-Za-z0-9][A-Za-z0-9-]{1,16}[A-Za-z0-9]",
            True,
            ("bsky.app",),
            r"/profile/([^/]+)\.bsky\.social/?",
        ),
        _platform(
            "mastodon",
            "Mastodon (mastodon.social)",
            "https://mastodon.social/@{username}",
            r"[A-Za-z0-9_]{1,30}",
            True,
            ("mastodon.social",),
            r"/@([^/@]+)/?",
        ),
        _platform(
            "hackernews",
            "Hacker News",
            "https://news.ycombinator.com/user?id={username}",
            r"[A-Za-z0-9_-]{2,15}",
            True,
            ("news.ycombinator.com",),
            r"/user\?id=([^&]+)",
            case_sensitive=True,
        ),
        _platform(
            "telegram",
            "Telegram",
            "https://t.me/{username}",
            r"[A-Za-z][A-Za-z0-9_]{3,31}",
            False,
            ("t.me", "telegram.me"),
            r"/([^/]+)/?",
        ),
        _platform(
            "x",
            "X (Twitter)",
            "https://x.com/{username}",
            r"[A-Za-z0-9_]{1,15}",
            False,
            ("x.com", "twitter.com", "www.x.com", "www.twitter.com"),
            r"/([^/]+)/?",
        ),
        _platform(
            "linkedin",
            "LinkedIn",
            "https://www.linkedin.com/in/{username}",
            r"[A-Za-z0-9-]{3,100}",
            False,
            ("linkedin.com", "www.linkedin.com", "ua.linkedin.com"),
            r"/in/([^/]+)/?",
        ),
        _platform(
            "facebook",
            "Facebook",
            "https://www.facebook.com/{username}",
            r"[A-Za-z0-9.]{5,50}",
            False,
            ("facebook.com", "www.facebook.com", "m.facebook.com"),
            r"/([^/?]+)/?",
        ),
        _platform(
            "instagram",
            "Instagram",
            "https://www.instagram.com/{username}/",
            r"[A-Za-z0-9_.]{1,30}",
            False,
            ("instagram.com", "www.instagram.com"),
            r"/([^/]+)/?",
        ),
        _platform(
            "threads",
            "Threads",
            "https://www.threads.net/@{username}",
            r"[A-Za-z0-9_.]{1,30}",
            False,
            ("threads.net", "www.threads.net", "threads.com", "www.threads.com"),
            r"/@([^/]+)/?",
        ),
        _platform(
            "tiktok",
            "TikTok",
            "https://www.tiktok.com/@{username}",
            r"[A-Za-z0-9_.]{2,24}",
            False,
            ("tiktok.com", "www.tiktok.com"),
            r"/@([^/]+)/?",
        ),
        _platform(
            "youtube",
            "YouTube",
            "https://www.youtube.com/@{username}",
            r"[A-Za-z0-9_.-]{3,30}",
            False,
            ("youtube.com", "www.youtube.com", "m.youtube.com"),
            r"/@([^/]+)/?",
        ),
        _platform(
            "reddit",
            "Reddit",
            "https://www.reddit.com/user/{username}/",
            r"[A-Za-z0-9_-]{3,20}",
            False,
            ("reddit.com", "www.reddit.com", "old.reddit.com"),
            r"/(?:user|u)/([^/]+)/?",
        ),
        _platform(
            "dou",
            "DOU",
            "https://dou.ua/users/{username}/",
            r"[A-Za-z0-9_-]{2,64}",
            False,
            ("dou.ua",),
            r"/users/([^/]+)/?",
        ),
    )
}
CHECKED = tuple(platform for platform in PLATFORMS.values() if platform.checked)


def normalize_username(text: str) -> str:
    """A username as people write it: without spaces around it or a leading "@"."""
    name = text.strip().removeprefix("@")
    if not name:
        raise InvalidInputError("the username is empty")
    if len(name) > MAX_USERNAME_LENGTH:
        raise InvalidInputError(f"a username has at most {MAX_USERNAME_LENGTH} characters")
    if not _USERNAME.fullmatch(name) or not any(char.isalnum() for char in name):
        raise InvalidInputError(f"{name!r} is not a username: use letters, digits, '.', '_' or '-'")
    return name


def platform_of(url: str) -> tuple[Platform, str] | None:
    """The platform and username of a profile address the candidate declared, if the
    address is a profile on a platform the program knows."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    target = parts.path + (f"?{parts.query}" if parts.query else "")
    for platform in PLATFORMS.values():
        if host not in platform.hosts:
            continue
        found = platform.path.fullmatch(target)
        if found and platform.allows(found.group(1)):
            return platform, found.group(1)
    return None


@dataclass(frozen=True)
class Account:
    """What a platform's interface says about one of its accounts."""

    platform: str
    username: str  # as the platform writes it
    profile_url: str
    display_name: str | None
    created_on: str | None  # YYYY-MM-DD
    kind: str = "user"  # "organisation" for a GitHub organisation, say


def assess_account(
    query: PersonQuery,
    account: Account,
    *,
    declared_username: bool,
    declared_profile: bool,
) -> MatchAssessment:
    """How likely the account is the candidate's.

    A profile the candidate gave is theirs by their own word. A username they declared is
    their identifier, so an account under it that also shows their name is strongly theirs;
    without a name it may be, and with another name it is probably someone else's. A
    username the analyst found is weaker evidence than a declared one."""
    reasons: list[Reason] = []
    if declared_profile:
        reasons.append(Reason(ReasonCode.PROFILE_DECLARED, {"url": account.profile_url}))
    elif declared_username:
        reasons.append(Reason(ReasonCode.USERNAME_DECLARED, {"username": account.username}))
    else:
        reasons.append(Reason(ReasonCode.USERNAME_FOUND, {"username": account.username}))
    name_band = Band.NONE
    if account.display_name and account.display_name.strip():
        named = match_person(query, PersonRecord((account.display_name,)))
        reasons.extend(r for r in named.reasons if r.code is not ReasonCode.BIRTH_DATE_UNKNOWN)
        name_band = named.band
    else:
        reasons.append(Reason(ReasonCode.ACCOUNT_HAS_NO_NAME))
    band = _account_band(declared_profile, declared_username, name_band, bool(account.display_name))
    return MatchAssessment(_SCORES[band], band, tuple(reasons), account.display_name or "")


def _account_band(
    declared_profile: bool, declared_username: bool, name_band: Band, has_name: bool
) -> Band:
    named = name_band in (Band.STRONG, Band.POSSIBLE)
    if declared_profile or (declared_username and named):
        return Band.STRONG
    if (declared_username and not has_name) or named:
        return Band.POSSIBLE
    return Band.WEAK
