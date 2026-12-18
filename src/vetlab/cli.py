"""The `vetlab` command: setup, imports, the demo and operations. It parses arguments and
calls the services; anything with an access rule goes through the API instead."""

import json
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import httpx
import typer
import uvicorn
from pydantic import ValidationError

from vetlab import __version__
from vetlab.db.engine import migrate
from vetlab.errors import VetlabError
from vetlab.services import audit, captures, imports, monitoring, retention, users
from vetlab.services.users import Role
from vetlab.settings import Settings
from vetlab.sources import edr
from vetlab.sources.download import download
from vetlab.wiring import Wiring, wired

app = typer.Typer(no_args_is_help=True, add_completion=False, help="Pre-employment vetting lab.")
db_app = typer.Typer(no_args_is_help=True, help="Database schema.")
user_app = typer.Typer(no_args_is_help=True, help="Users and API keys.")
import_app = typer.Typer(no_args_is_help=True, help="Import bulk registers.")
world_app = typer.Typer(no_args_is_help=True, help="The synthetic world.")
monitor_app = typer.Typer(no_args_is_help=True, help="Scheduled monitoring.")
app.add_typer(db_app, name="db")
app.add_typer(monitor_app, name="monitor")
app.add_typer(user_app, name="user")
app.add_typer(import_app, name="import")
app.add_typer(world_app, name="world")
MAX_DOWNLOAD = 4 * 1024**3


def now() -> datetime:
    return datetime.now(UTC)


def settings() -> Settings:
    try:
        return Settings()  # the fields come from the environment
    except ValidationError as error:
        problems = "; ".join(
            f"VETLAB_{'_'.join(str(part) for part in issue['loc']).upper()}: {issue['msg']}"
            for issue in error.errors()
        )
        raise VetlabError(f"configuration: {problems}") from error


@contextmanager
def wiring() -> Iterator[Wiring]:
    with wired(settings()) as wires:
        yield wires


@app.command()
def version() -> None:
    """Print the version."""
    print(f"vetlab {__version__}")


@db_app.command("upgrade")
def db_upgrade() -> None:
    """Apply migrations, as the owner role (VETLAB_MIGRATIONS_DATABASE_URL)."""
    migrate(settings().owner_url)
    print("database schema is up to date")


@user_app.command("add")
def user_add(username: str, role: Annotated[Role, typer.Option()] = Role.ANALYST) -> None:
    """Create a user and print their API key once."""
    with wiring() as wires, wires.sessions.begin() as session:
        actor, key = users.create_user(session, username, role, now())
    print(f"created {actor.role.value} {actor.username}")
    print(f"API key (shown once, store it now): {key}")


@user_app.command("rotate-key")
def user_rotate_key(username: str) -> None:
    """Replace a user's API key; the old one stops working at once."""
    with wiring() as wires, wires.sessions.begin() as session:
        key = users.rotate_key(session, username, now())
    print(f"new API key for {username} (shown once): {key}")


@user_app.command("disable")
def user_disable(username: str) -> None:
    with wiring() as wires, wires.sessions.begin() as session:
        users.set_active(session, username, False, now())
    print(f"disabled {username}")


@user_app.command("enable")
def user_enable(username: str) -> None:
    with wiring() as wires, wires.sessions.begin() as session:
        users.set_active(session, username, True, now())
    print(f"enabled {username}")


@contextmanager
def _local_file(source: str, name: str) -> Iterator[Path]:
    """A path as given, or a URL downloaded to a temporary file for the import."""
    if not source.startswith(("https://", "http://")):
        path = Path(source)
        if not path.is_file():
            raise VetlabError(f"{path} is not a file")
        yield path
        return
    with tempfile.TemporaryDirectory() as folder, httpx.Client(timeout=120) as client:
        print(f"downloading {source}")
        yield download(client, source, Path(folder), source=name, max_bytes=MAX_DOWNLOAD).path


@import_app.command("opensanctions")
def import_opensanctions(source: str) -> None:
    """Import targets.simple.csv (a path or URL) as the active sanctions snapshot."""
    with wiring() as wires, _local_file(source, "opensanctions") as path:
        result = imports.import_opensanctions(wires.sessions, path, now)
    _print_import(result)


@import_app.command("edr")
def import_edr(source: str) -> None:
    """Import the register's UO.zip (a path or URL) as the active register snapshot."""
    with wiring() as wires, _local_file(source, "ua_edr") as path:
        result = imports.import_edr(wires.sessions, path, now)
    _print_import(result)


def _print_import(result: imports.ImportResult) -> None:
    print(
        f"{result.source}: {result.records} records from {result.file_name} "
        f"(sha256 {result.sha256}); {result.skipped} skipped"
    )


@app.command("inspect-edr")
def inspect_edr(path: Path, limit: Annotated[int | None, typer.Option()] = None) -> None:
    """Show the field shapes of a UO.zip without names, to check the parser against it."""
    with edr.open_uo_xml(path) as stream:
        profile = edr.profile_fields(stream, limit)
    for section, counts in profile.items():
        print(f"[{section}]")
        for key, count in sorted(counts.items(), key=lambda item: -item[1])[:15]:
            print(f"  {count:>9}  {key[:100]}")


@world_app.command("write")
def world_write(directory: Path) -> None:
    """Write the synthetic world as targets.simple.csv and UO.zip."""
    from vetlab.synthetic import files
    from vetlab.synthetic.world import build_world

    world = build_world()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "targets.simple.csv").write_bytes(files.opensanctions_csv(world))
    (directory / "UO.zip").write_bytes(files.edr_zip(world))
    print(f"wrote targets.simple.csv and UO.zip to {directory}")


@world_app.command("serve")
def world_serve(host: str = "127.0.0.1", port: int = 8090) -> None:
    """Serve the synthetic sources over HTTP."""
    from vetlab.synthetic.server import create_app

    uvicorn.run(create_app(), host=host, port=port, log_level="info")


@app.command()
def demo(out: Annotated[Path, typer.Option()] = Path("out")) -> None:
    """Run the whole workflow on the synthetic world and write the reports."""
    from vetlab.demo import run_demo

    outcomes = run_demo(settings(), out)
    for outcome in outcomes:
        print(
            f"{outcome.candidate:<12} {outcome.reference}  overall={outcome.overall:<9} "
            f"findings={outcome.findings} discrepancies={outcome.discrepancies} "
            f"confirmed={outcome.confirmed} rejected={outcome.rejected} "
            f"hits={outcome.hits} relevant={outcome.relevant_hits} captures={outcome.captures}"
            + (f" UNEXPECTED={outcome.unexpected}" if outcome.unexpected else "")
        )
    problems = {outcome.capture_problem for outcome in outcomes if outcome.capture_problem}
    for problem in sorted(problems):
        print(f"captures skipped: {problem}")
        print("  install a browser for them: uv run playwright install chromium")
    print(f"reports in {out}/")


@app.command()
def api(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Serve the HTTP API."""
    from vetlab.api.app import create_app

    uvicorn.run(create_app(settings()), host=host, port=port, proxy_headers=True)


@app.command("capture-service")
def capture_service(host: str = "127.0.0.1", port: int = 8100) -> None:
    """Serve page captures for the API; meant for a container of its own."""
    from vetlab.capture_service import CaptureSettings, create_capture_app

    try:
        capture_settings = CaptureSettings()  # the fields come from the environment
    except ValidationError as error:
        raise VetlabError(f"configuration: {error.error_count()} problems") from error
    uvicorn.run(create_capture_app(capture_settings), host=host, port=port)


@monitor_app.command("run-due")
def monitor_run_due(
    limit: Annotated[int, typer.Option(min=1, max=500)] = 50,
    every: Annotated[
        int | None, typer.Option(min=60, help="keep running, once every this many seconds")
    ] = None,
) -> None:
    """Run the watches whose time has come and collect finished archive copies. Meant for
    a timer (systemd or cron) every hour or so, or for a container with --every."""
    with wiring() as wires:
        while True:
            _run_due_once(wires, limit)
            if every is None:
                return
            time.sleep(every)


def _run_due_once(wires: Wiring, limit: int) -> None:
    summaries = monitoring.run_due(wires.sessions, wires.monitor, now, limit)
    archived = captures.refresh_archives(wires.sessions, wires.captures.wayback, now)
    for summary in summaries:
        state = f"stopped ({summary.stopped})" if summary.stopped else "ran"
        failed = [key for key, value in summary.sources.items() if value["status"] == "failed"]
        print(
            f"{summary.reference or summary.case_id}: {state}, {summary.new_hits} new hits, "
            f"{summary.to_review} to review" + (f", failed: {', '.join(failed)}" if failed else ""),
            flush=True,
        )
    print(f"{len(summaries)} watches, {archived} archive copies settled", flush=True)


@app.command("audit-verify")
def audit_verify() -> None:
    """Check the audit log's hash chain; exits 1 when it is broken."""
    with wiring() as wires, wires.sessions() as session:
        result = audit.verify(session)
    print(json.dumps({"entries": result.entries, "broken_at": result.broken_at}))
    if result.broken_at is not None:
        raise typer.Exit(1)


@app.command("purge-expired")
def purge_expired(dry_run: Annotated[bool, typer.Option("--dry-run")] = False) -> None:
    """Delete cases whose retention date has passed."""
    with wiring() as wires:
        result = retention.purge_expired(
            wires.sessions, wires.blobs, now().date(), now, dry_run=dry_run
        )
    verb = "would delete" if dry_run else "deleted"
    print(f"{verb} {result.cases} cases and {result.files} evidence files")


def main() -> None:
    try:
        app()
    except VetlabError as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
