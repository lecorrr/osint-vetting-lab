"""Building the adapters from settings: the one place that knows which implementation runs."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass

import httpx

from vetlab import __version__
from vetlab.blobs import BlobStore
from vetlab.core.images import Downloader, Inspector
from vetlab.db.engine import SessionFactory, make_engine, make_session_factory
from vetlab.imaging.countries import country_index
from vetlab.imaging.inspect import LocalInspector
from vetlab.services.captures import CaptureTools
from vetlab.services.images import ImageTools
from vetlab.services.monitoring import MonitorTools
from vetlab.services.presence import PresenceTools
from vetlab.services.screening import ScreeningTools
from vetlab.settings import Settings
from vetlab.sources import (
    accounts,
    companies_house,
    courtlistener,
    crtsh,
    feeds,
    gdelt,
    hibp,
    rdap,
    telegram,
    wayback,
)
from vetlab.sources.capture import BrowserCapturer, Capturer
from vetlab.sources.capture_client import RemoteCapturer
from vetlab.sources.http import HttpSource
from vetlab.sources.images import ImageDownloader
from vetlab.sources.imaging_client import RemoteImaging
from vetlab.sources.netguard import UrlGuard

USER_AGENT = f"osint-vetting-lab/{__version__} (pre-employment screening; consent recorded)"


@dataclass(frozen=True)
class Wiring:
    settings: Settings
    sessions: SessionFactory
    blobs: BlobStore
    tools: ScreeningTools
    monitor: MonitorTools
    captures: CaptureTools
    images: ImageTools


@dataclass
class _Clients:
    """Opens httpx clients with the shared timeout and user agent, closed with the stack."""

    stack: ExitStack
    settings: Settings

    def source(
        self,
        name: str,
        interval_s: float,
        base_url: str = "",
        headers: dict[str, str] | None = None,
        auth: httpx.Auth | None = None,
    ) -> HttpSource:
        client = self.stack.enter_context(
            httpx.Client(
                base_url=base_url,
                timeout=httpx.Timeout(self.settings.http_timeout_s),
                headers={"User-Agent": USER_AGENT} | (headers or {}),
                auth=auth,
            )
        )
        return HttpSource(client, source=name, min_interval_s=interval_s * self.settings.http_pace)


@contextmanager
def wired(settings: Settings) -> Iterator[Wiring]:
    """Everything the entry points need, closed again when the block ends."""
    settings.check()
    engine = make_engine(settings.database_url)
    with ExitStack() as stack:
        stack.callback(engine.dispose)
        clients = _Clients(stack, settings)
        blobs = BlobStore(settings.evidence_dir)
        archive = _wayback(clients)
        tools = ScreeningTools(
            blobs,
            settings.policy,
            _companies_house(clients),
            _courtlistener(clients),
            _hibp(clients),
            _presence(clients, archive),
        )
        monitor = MonitorTools(
            blobs,
            settings.policy,
            settings.monitoring,
            gdelt.Gdelt(clients.source(gdelt.SOURCE, gdelt.MIN_INTERVAL_S, settings.gdelt_url)),
            feeds.FeedReader(clients.source(feeds.SOURCE, feeds.MIN_INTERVAL_S)),
            telegram.TelegramPreview(
                clients.source(telegram.SOURCE, telegram.MIN_INTERVAL_S, settings.telegram_url),
                base_url=settings.telegram_url,
            ),
        )
        service = _capture_service(stack, settings)
        captures = CaptureTools(blobs, settings.policy, _capturer(service, settings), archive)
        inspector, downloader = _imaging(service, settings)
        images = ImageTools(blobs, settings.policy, inspector, downloader, country_index())
        yield Wiring(
            settings, make_session_factory(engine), blobs, tools, monitor, captures, images
        )


def _companies_house(clients: _Clients) -> companies_house.CompaniesHouse | None:
    key = clients.settings.companies_house_api_key
    if key is None:
        return None
    return companies_house.CompaniesHouse(
        clients.source(
            companies_house.SOURCE,
            companies_house.MIN_INTERVAL_S,
            clients.settings.companies_house_url,
            auth=httpx.BasicAuth(key.get_secret_value(), ""),
        )
    )


def _courtlistener(clients: _Clients) -> courtlistener.CourtListener | None:
    token = clients.settings.courtlistener_token
    if token is None:
        return None
    return courtlistener.CourtListener(
        clients.source(
            courtlistener.SOURCE,
            courtlistener.MIN_INTERVAL_S,
            clients.settings.courtlistener_url,
            headers={"Authorization": f"Token {token.get_secret_value()}"},
        ),
        base_url=clients.settings.courtlistener_url,
    )


def _hibp(clients: _Clients) -> hibp.Hibp | None:
    key = clients.settings.hibp_api_key
    if key is None:
        return None
    return hibp.Hibp(
        clients.source(
            hibp.SOURCE,
            hibp.MIN_INTERVAL_S,
            clients.settings.hibp_url,
            headers={"hibp-api-key": key.get_secret_value()},
        )
    )


def _presence(clients: _Clients, archive: wayback.Wayback | None) -> PresenceTools:
    """Registries, certificate logs, the archive's index and the platforms' interfaces.
    None needs a key; a GitHub token only raises the hourly limit."""
    settings = clients.settings
    github = {"Accept": "application/vnd.github+json"}
    if settings.github_token is not None:
        github["Authorization"] = f"Bearer {settings.github_token.get_secret_value()}"
    platforms: list[tuple[type[accounts.PlatformSource], str, dict[str, str]]] = [
        (accounts.GitHub, settings.github_url, github),
        (accounts.GitLab, settings.gitlab_url, {}),
        (accounts.Codeberg, settings.codeberg_url, {}),
        (accounts.Bluesky, settings.bluesky_url, {}),
        (accounts.Mastodon, settings.mastodon_url, {}),
        (accounts.HackerNews, settings.hackernews_url, {}),
    ]
    return PresenceTools(
        rdap=rdap.Rdap(
            clients.source(rdap.SOURCE, rdap.MIN_INTERVAL_S),
            bootstrap_url=settings.rdap_bootstrap_url,
        ),
        crtsh=crtsh.CrtSh(clients.source(crtsh.SOURCE, crtsh.MIN_INTERVAL_S, settings.crtsh_url)),
        wayback=archive,
        accounts={
            kind.platform: kind(
                clients.source(kind.platform, accounts.MIN_INTERVAL_S, url, headers=headers)
            )
            for kind, url, headers in platforms
        },
    )


def _wayback(clients: _Clients) -> wayback.Wayback | None:
    settings = clients.settings
    if not settings.wayback_enabled:
        return None
    headers = {"Accept": "application/json"}
    if settings.wayback_access_key and settings.wayback_secret_key:
        access = settings.wayback_access_key.get_secret_value()
        secret = settings.wayback_secret_key.get_secret_value()
        headers["Authorization"] = f"LOW {access}:{secret}"
    return wayback.Wayback(
        clients.source(wayback.SOURCE, wayback.MIN_INTERVAL_S, headers=headers),
        can_save="Authorization" in headers,
        archive_url=settings.wayback_archive_url,
        web_url=settings.wayback_web_url,
    )


def _capture_service(stack: ExitStack, settings: Settings) -> httpx.Client | None:
    """A client for the capture service, when one is configured."""
    if not (settings.capture_service_url and settings.capture_token):
        return None
    return stack.enter_context(
        httpx.Client(
            base_url=settings.capture_service_url,
            timeout=httpx.Timeout(settings.capture_timeout_s + 30),
            headers={
                "User-Agent": USER_AGENT,
                "Authorization": f"Bearer {settings.capture_token.get_secret_value()}",
            },
        )
    )


def _imaging(
    service: httpx.Client | None, settings: Settings
) -> tuple[Inspector, Downloader | None]:
    """With a capture service, images are downloaded and decoded there, never here."""
    if service is not None:
        remote = RemoteImaging(service)
        return remote, remote
    return LocalInspector(), ImageDownloader(UrlGuard(), timeout_s=settings.capture_timeout_s)


def _capturer(service: httpx.Client | None, settings: Settings) -> Capturer | None:
    if not settings.capture_enabled:
        return None
    if service is not None:
        return RemoteCapturer(service)
    return BrowserCapturer(
        UrlGuard(),
        executable_path=settings.browser_path,
        sandbox=settings.browser_sandbox,
        timeout_s=settings.capture_timeout_s,
    )
