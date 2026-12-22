"""The `vetlab` command: setup, imports, the demo and operations. It parses arguments and
calls the services; anything with an access rule goes through the API instead."""

import json
import sys
import tempfile
import time
import uuid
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
from vetlab.core.images import MAX_IMAGE_BYTES
from vetlab.db.engine import migrate
from vetlab.errors import VetlabError
from vetlab.imaging.countries import country_index
from vetlab.imaging.inspect import LocalInspector
from vetlab.services import (
    audit,
    captures,
    images,
    imports,
    monitoring,
    references,
    retention,
    users,
)
from vetlab.services.users import Role
from vetlab.settings import Settings, load_policy
from vetlab.sources import edr
from vetlab.sources.download import download
from vetlab.wiring import Wiring, wired

app = typer.Typer(no_args_is_help=True, add_completion=False, help="Pre-employment vetting lab.")
db_app = typer.Typer(no_args_is_help=True, help="Database schema.")
user_app = typer.Typer(no_args_is_help=True, help="Users and API keys.")
import_app = typer.Typer(no_args_is_help=True, help="Import bulk registers.")
world_app = typer.Typer(no_args_is_help=True, help="The synthetic world.")
monitor_app = typer.Typer(no_args_is_help=True, help="Scheduled monitoring.")
image_app = typer.Typer(no_args_is_help=True, help="Image files.")
reference_app = typer.Typer(
    no_args_is_help=True, help="The reference library of known forged or reused images."
)
app.add_typer(db_app, name="db")
app.add_typer(image_app, name="image")
app.add_typer(reference_app, name="reference")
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
            f"hits={outcome.hits} relevant={outcome.relevant_hits} captures={outcome.captures} "
            f"images={outcome.images} relevant_images={outcome.relevant_images} "
            f"connections={outcome.connections} risk_paths={outcome.risk_paths} "
            f"websites={outcome.websites} accounts={outcome.accounts} "
            f"searches={outcome.searches}"
            + (f" UNEXPECTED={outcome.unexpected}" if outcome.unexpected else "")
        )
    problems = {outcome.capture_problem for outcome in outcomes if outcome.capture_problem}
    for problem in sorted(problems):
        print(f"captures skipped: {problem}")
        print("  install a browser for them: uv run playwright install chromium")
    print(f"reports and connection exports in {out}/")


@app.command()
def api(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Serve the HTTP API."""
    from vetlab.api.app import create_app

    uvicorn.run(create_app(settings()), host=host, port=port, proxy_headers=True)


@app.command("capture-service")
def capture_service(host: str = "127.0.0.1", port: int = 8100) -> None:
    """Serve page captures, image downloads and image decoding for the API; meant for a
    container of its own."""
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


def _read_image(path: Path) -> bytes:
    if not path.is_file():
        raise VetlabError(f"{path} is not a file")
    if path.stat().st_size > MAX_IMAGE_BYTES:
        raise VetlabError(f"{path} is larger than {MAX_IMAGE_BYTES} bytes")
    return path.read_bytes()


@image_app.command("inspect")
def image_inspect(
    path: Path,
    policy: Annotated[Path | None, typer.Option(help="policy file for the hostile states")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Show what an image file says about itself: camera, software, dates, GPS position
    and country, the embedded thumbnail, perceptual hashes and the signals. Needs no
    database; the file is decoded in this process."""
    hostile = load_policy(policy).hostile_states
    found = images.describe(_read_image(path), LocalInspector(), country_index(), hostile)
    if as_json:
        print(json.dumps(found, ensure_ascii=False, indent=2))
        return
    facts = found["facts"]
    print(f"{path.name}: {found['format']} {found['width']}x{found['height']}")
    print(f"sha256 {found['sha256']}")
    for key in ("camera_make", "camera_model", "software", "creator_tool", "taken_at"):
        if facts.get(key):
            print(f"  {key}: {facts[key]}")
    if facts.get("modified_at"):
        print(f"  modified_at: {facts['modified_at']}")
    if facts.get("gps"):
        gps, place = facts["gps"], facts.get("place") or {}
        names = place.get("names") or ["?", "unknown"]
        print(f"  gps: {gps['lat']:.6f}, {gps['lon']:.6f} ({names[1]})")
    hashes = found["hashes"]
    print(f"  hashes: a {hashes['average']} d {hashes['difference']} p {hashes['perceptual']}")
    for signal in found["signals"]:
        values = ", ".join(f"{k}={v}" for k, v in signal["values"].items() if v not in ("", None))
        print(f"signal {signal['code']}" + (f": {values}" if values else ""))


@reference_app.command("add")
def reference_add(
    path: Path,
    label: Annotated[str, typer.Option(help="what the image is, 3 to 200 characters")],
    note: Annotated[str, typer.Option(help="where it was seen and why it is here")] = "",
) -> None:
    """Add an image's fingerprints to the library; the picture itself is not kept."""
    data = _read_image(path)
    with wiring() as wires, wires.sessions.begin() as session:
        reference = references.add_reference(
            session, data, label=label, note=note, inspector=wires.images.inspector, now=now()
        )
        print(f"added {reference.id} {reference.label!r} p={reference.perceptual_hash}")


@reference_app.command("list")
def reference_list() -> None:
    with wiring() as wires, wires.sessions() as session:
        for reference in references.list_references(session):
            print(
                f"{reference.id}  {reference.added_at:%Y-%m-%d}  p={reference.perceptual_hash}  "
                f"{reference.label}"
            )


@reference_app.command("remove")
def reference_remove(reference_id: uuid.UUID) -> None:
    with wiring() as wires, wires.sessions.begin() as session:
        references.remove_reference(session, reference_id, now())
    print(f"removed {reference_id}")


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
