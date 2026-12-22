from collections.abc import Iterator

import httpx
import pytest
from pydantic import SecretStr

from vetlab.settings import Settings
from vetlab.sources.capture import BrowserCapturer
from vetlab.sources.capture_client import RemoteCapturer
from vetlab.synthetic.server import RunningServer, serve_in_background
from vetlab.synthetic.world import build_world
from vetlab.wiring import wired

DB = "postgresql+psycopg://u:p@localhost:1/db"  # never connected to in these tests


@pytest.mark.parametrize(
    ("values", "capturer", "archive"),
    [
        ({}, BrowserCapturer, True),
        (
            {"capture_service_url": "http://capture:8100", "capture_token": SecretStr("t" * 32)},
            RemoteCapturer,
            True,
        ),
        ({"capture_enabled": False, "wayback_enabled": False}, type(None), False),
    ],
)
def test_settings_choose_how_pages_are_captured(
    values: dict[str, object], capturer: type, archive: bool
) -> None:
    settings = Settings.model_validate({"database_url": DB, **values})
    with wired(settings) as wiring:
        assert isinstance(wiring.captures.capturer, capturer)
        assert (wiring.captures.wayback is not None) is archive
        assert wiring.tools.hibp is None
        assert wiring.monitor.unavailable("feeds") == "not_configured"
        assert wiring.monitor.unavailable("gdelt") is None


def test_keys_switch_on_breach_checks_and_archive_saves() -> None:
    settings = Settings.model_validate(
        {
            "database_url": DB,
            "hibp_api_key": SecretStr("k"),
            "wayback_access_key": SecretStr("a"),
            "wayback_secret_key": SecretStr("b"),
        }
    )
    with wired(settings) as wiring:
        assert wiring.tools.hibp is not None
        assert wiring.captures.wayback is not None
        assert wiring.captures.wayback.can_save


def test_an_empty_key_in_the_environment_counts_as_no_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Compose passes `${VETLAB_HIBP_API_KEY:-}`, an empty string, when the key is unset.
    for name in ("HIBP_API_KEY", "COMPANIES_HOUSE_API_KEY", "GITHUB_TOKEN"):
        monkeypatch.setenv(f"VETLAB_{name}", "")
    monkeypatch.setenv("VETLAB_DATABASE_URL", DB)
    settings = Settings()  # the URL comes from the environment
    assert (settings.hibp_api_key, settings.companies_house_api_key, settings.github_token) == (
        None,
        None,
        None,
    )
    with wired(settings) as wiring:
        assert wiring.tools.hibp is None
        assert wiring.tools.companies_house is None


def test_presence_sources_are_wired_with_a_github_token_when_there_is_one() -> None:
    settings = Settings.model_validate({"database_url": DB, "github_token": SecretStr("ghp_x")})
    with wired(settings) as wiring:
        presence = wiring.tools.presence
        assert sorted(presence.accounts) == [
            "bluesky",
            "codeberg",
            "github",
            "gitlab",
            "hackernews",
            "mastodon",
        ]
        assert presence.rdap is not None
        assert presence.crtsh is not None
        assert presence.wayback is wiring.captures.wayback


@pytest.fixture(scope="module")
def server() -> Iterator[RunningServer]:
    with serve_in_background(build_world()) as running:
        yield running


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/news/no-such-article", 404),
        ("/in/no-such-person", 404),
        ("/ua/no-such-entry", 404),
        ("/topic/topic-4417", 200),
        ("/feeds/it-forum.xml", 404),
        ("/feeds/no-such-feed.rss", 404),
        ("/gdelt/api/v2/doc/doc?query=x&startdatetime=1&enddatetime=2&mode=TimelineVol", 200),
    ],
)
def test_the_synthetic_web_answers_like_the_real_one(
    server: RunningServer, path: str, status: int
) -> None:
    response = httpx.get(server.base_url + path)
    assert response.status_code == status
    if path.startswith("/topic"):
        assert "Northgate Signals" in response.text
    if path.startswith("/gdelt"):
        assert response.text == "Unsupported mode or format."
