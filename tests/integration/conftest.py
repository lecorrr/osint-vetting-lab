import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
import psycopg
import pytest
from sqlalchemy import Engine, create_engine

from tests.conftest import ROOT, required_env
from vetlab.services import imports, users
from vetlab.services.captures import CaptureTools
from vetlab.services.monitoring import FeedConfig, MonitoringConfig, MonitorTools
from vetlab.services.screening import ScreeningTools
from vetlab.services.users import Actor, Role
from vetlab.settings import Settings
from vetlab.sources import companies_house, courtlistener, feeds, gdelt, hibp, telegram, wayback
from vetlab.sources.capture import PageCapture
from vetlab.sources.http import HttpSource
from vetlab.synthetic import files
from vetlab.synthetic.server import HIBP_KEY, RunningServer, serve_in_background
from vetlab.synthetic.world import World, build_world
from vetlab.wiring import Wiring, wired

TEST_DATABASE = "vetlab_test"
# The synthetic server shares the test process; under coverage on a busy two-core machine
# httpx's 5-second default can run out while it answers.
TIMEOUT_S = 30.0


@dataclass(frozen=True)
class DatabaseUrls:
    owner: str
    app: str


@pytest.fixture(scope="session")
def database() -> DatabaseUrls:
    """A fresh database with the production roles, migrated through the real CLI command."""
    admin_url = required_env("TEST_DATABASE_ADMIN_URL")
    psql = shutil.which("psql")
    if psql is None:
        pytest.fail("the integration tests need the psql client on PATH")
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DATABASE} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {TEST_DATABASE}")
    # Roles are per server: on one that already has them (the Compose one), their passwords
    # stay what they are, so the tests must be told them.
    owner_password = os.environ.get("TEST_OWNER_PASSWORD") or "vetlab_owner"
    app_password = os.environ.get("TEST_APP_PASSWORD") or "vetlab_app"
    _run(
        psql,
        admin_url,
        "--quiet",
        "-v",
        f"owner_password={owner_password}",
        "-v",
        f"app_password={app_password}",
        "-v",
        f"database={TEST_DATABASE}",
        "-f",
        str(ROOT / "deploy" / "postgres" / "roles.sql"),
    )
    location = urlsplit(admin_url)
    server = f"{location.hostname}:{location.port or 5432}/{TEST_DATABASE}"
    urls = DatabaseUrls(
        owner=f"postgresql+psycopg://vetlab_owner:{quote(owner_password, safe='')}@{server}",
        app=f"postgresql+psycopg://vetlab_app:{quote(app_password, safe='')}@{server}",
    )
    _run(
        sys.executable,
        "-m",
        "vetlab.cli",
        "db",
        "upgrade",
        env=os.environ | {"VETLAB_DATABASE_URL": urls.owner},
    )
    return urls


def _run(*command: str, env: dict[str, str] | None = None) -> None:
    result = subprocess.run(command, check=False, capture_output=True, text=True, env=env)
    if result.returncode != 0:
        pytest.fail(f"{command[0]} failed:\n{result.stdout}\n{result.stderr}")


@pytest.fixture(scope="session")
def owner_engine(database: DatabaseUrls) -> Iterator[Engine]:
    engine = create_engine(database.owner)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def settings(database: DatabaseUrls, tmp_path_factory: pytest.TempPathFactory) -> Settings:
    return Settings(database_url=database.app, evidence_dir=tmp_path_factory.mktemp("evidence"))


@pytest.fixture(scope="session")
def wiring(settings: Settings) -> Iterator[Wiring]:
    with wired(settings) as wires:
        yield wires


@pytest.fixture(scope="session")
def world() -> World:
    return build_world()


@pytest.fixture(scope="session")
def server(world: World) -> Iterator[RunningServer]:
    with serve_in_background(world) as running:
        yield running


@pytest.fixture(scope="session")
def tools(wiring: Wiring, server: RunningServer) -> Iterator[ScreeningTools]:
    """Screening tools with every source, the API ones pointed at the synthetic server."""
    with (
        httpx.Client(
            base_url=server.companies_house,
            auth=httpx.BasicAuth("synthetic", ""),
            timeout=TIMEOUT_S,
        ) as house_client,
        httpx.Client(
            base_url=server.courtlistener,
            headers={"Authorization": "Token synthetic"},
            timeout=TIMEOUT_S,
        ) as court_client,
    ):
        yield ScreeningTools(
            wiring.blobs,
            wiring.settings.policy,
            companies_house.CompaniesHouse(
                HttpSource(house_client, source="gb_companies_house", min_interval_s=0)
            ),
            courtlistener.CourtListener(
                HttpSource(court_client, source="us_courtlistener", min_interval_s=0),
                base_url=server.courtlistener,
            ),
        )


@pytest.fixture(scope="session")
def clients() -> Iterator[Callable[..., HttpSource]]:
    """HTTP sources for the synthetic server, unpaced, all closed at the end."""
    opened: list[httpx.Client] = []

    def source(name: str, base_url: str = "", headers: dict[str, str] | None = None) -> HttpSource:
        client = httpx.Client(base_url=base_url, headers=headers or {}, timeout=TIMEOUT_S)
        opened.append(client)
        return HttpSource(client, source=name, min_interval_s=0)

    yield source
    for client in opened:
        client.close()


@pytest.fixture(scope="session")
def breach_tools(
    tools: ScreeningTools, server: RunningServer, clients: Callable[..., HttpSource]
) -> ScreeningTools:
    source = clients(hibp.SOURCE, server.hibp, {"hibp-api-key": HIBP_KEY})
    return replace(tools, hibp=hibp.Hibp(source))


@pytest.fixture(scope="session")
def monitor(
    wiring: Wiring, world: World, server: RunningServer, clients: Callable[..., HttpSource]
) -> MonitorTools:
    """Monitoring pointed at the fictional media."""
    return MonitorTools(
        wiring.blobs,
        wiring.settings.policy,
        MonitoringConfig(
            tuple(FeedConfig(f.name, server.feed(f.name, f.kind)) for f in world.media.feeds),
            world.media.channels,
        ),
        gdelt.Gdelt(clients(gdelt.SOURCE, server.gdelt)),
        feeds.FeedReader(clients(feeds.SOURCE)),
        telegram.TelegramPreview(clients(telegram.SOURCE, server.telegram), server.telegram),
    )


class FakeCapturer:
    """Pretends to open pages: a capture needs no browser in these tests."""

    def __init__(self) -> None:
        self.urls: list[str] = []

    def capture(self, url: str) -> PageCapture:
        self.urls.append(url)
        return PageCapture(
            url,
            url,
            200,
            f"Page {len(self.urls)}",
            b"\x89PNG\r\n\x1a\n" + url.encode(),
            f"<html><body>{url}</body></html>".encode(),
            datetime.now(UTC),
            True,
            False,
            (),
        )


@pytest.fixture
def capture_tools(
    wiring: Wiring, server: RunningServer, clients: Callable[..., HttpSource]
) -> CaptureTools:
    archive = wayback.Wayback(
        clients(wayback.SOURCE, headers={"Authorization": "LOW a:b"}),
        can_save=True,
        archive_url=server.wayback,
        web_url=server.wayback,
    )
    return CaptureTools(wiring.blobs, wiring.settings.policy, FakeCapturer(), archive)


@pytest.fixture(scope="session")
def world_files(world: World, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    folder = tmp_path_factory.mktemp("world")
    csv_path, zip_path = folder / "targets.simple.csv", folder / "UO.zip"
    csv_path.write_bytes(files.opensanctions_csv(world))
    zip_path.write_bytes(files.edr_zip(world))
    return csv_path, zip_path


def now() -> datetime:
    return datetime.now(UTC)


@pytest.fixture(scope="session")
def imported(wiring: Wiring, world_files: tuple[Path, Path]) -> None:
    imports.import_opensanctions(wiring.sessions, world_files[0], now)
    imports.import_edr(wiring.sessions, world_files[1], now)


@pytest.fixture
def clock() -> Callable[[], datetime]:
    return now


def make_user(wiring: Wiring, role: Role) -> tuple[Actor, str]:
    with wiring.sessions.begin() as session:
        return users.create_user(session, f"{role.value}-{uuid.uuid4().hex[:10]}", role, now())


@pytest.fixture
def analyst(wiring: Wiring) -> Actor:
    return make_user(wiring, Role.ANALYST)[0]


@pytest.fixture
def supervisor(wiring: Wiring) -> Actor:
    return make_user(wiring, Role.SUPERVISOR)[0]
