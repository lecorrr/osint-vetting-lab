"""Imports, the audit chain, retention, reports, the CLI and the demo, against PostgreSQL."""

import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, select, text, update
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from tests.integration.conftest import DatabaseUrls, make_user
from tests.integration.helpers import open_case
from vetlab.blobs import EvidenceIntegrityError
from vetlab.cli import app as cli_app
from vetlab.db import registry
from vetlab.db.tables import AuditEntry, Case, Evidence, SourceSnapshot
from vetlab.demo import run_demo
from vetlab.errors import DataFormatError
from vetlab.services import audit, imports, retention, review, screening
from vetlab.services.reports import render_report
from vetlab.services.screening import ScreeningTools
from vetlab.services.users import Actor, Role
from vetlab.settings import Settings
from vetlab.synthetic import files
from vetlab.synthetic.world import BOREI, World
from vetlab.wiring import Wiring

pytestmark = pytest.mark.usefixtures("imported")


def test_the_live_record_wins_over_a_terminated_duplicate(wiring: Wiring) -> None:
    with wiring.sessions() as session:
        snapshot = registry.active_snapshot(session, "ua_edr")
        assert snapshot is not None
        company = registry.edr_company(session, snapshot.id, BOREI)
    assert company is not None
    assert company.status == "зареєстровано"
    assert company.short_name == "ТОВ «БОРЕЙ ТЕХПОСТАЧ»"


def test_a_new_import_replaces_the_snapshot_and_a_failed_one_changes_nothing(
    wiring: Wiring, world: World, tmp_path: Path, clock: Callable[[], datetime]
) -> None:
    with wiring.sessions() as session:
        before = registry.active_snapshot(session, "opensanctions")
    csv_path = tmp_path / "targets.simple.csv"
    csv_path.write_bytes(files.opensanctions_csv(world))
    result = imports.import_opensanctions(wiring.sessions, csv_path, clock)
    with wiring.sessions() as session:
        after = registry.active_snapshot(session, "opensanctions")
        assert before is not None
        assert after is not None
        assert after.id != before.id
        assert registry.count_rows(session, before.id)["os_entities"] == 0
        assert registry.count_rows(session, after.id)["os_entities"] == result.records
        old = session.get_one(SourceSnapshot, before.id)
        assert old.status == "superseded"
    broken = tmp_path / "broken.csv"
    broken.write_text("id,schema,name\n")
    with pytest.raises(DataFormatError, match="lacks the columns"):
        imports.import_opensanctions(wiring.sessions, broken, clock)
    with wiring.sessions() as session:
        assert registry.active_snapshot(session, "opensanctions") == after
        last = session.scalars(select(AuditEntry).order_by(AuditEntry.id.desc()).limit(1)).one()
    assert (last.action, last.details["error"]) == ("register.import_failed", "DataFormatError")


def test_the_audit_chain_holds_and_a_changed_entry_is_found(
    wiring: Wiring, owner_engine: Engine, analyst: Actor
) -> None:
    with wiring.sessions() as session:
        report = audit.verify(session)
    assert report.broken_at is None
    assert report.entries > 0
    with owner_engine.connect() as connection:
        transaction = connection.begin()
        try:
            target = connection.scalar(text("SELECT min(id) FROM audit_log"))
            connection.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
            connection.execute(
                update(AuditEntry).where(AuditEntry.id == target).values(action="tampered")
            )
            with Session(bind=connection) as session:
                assert audit.verify(session).broken_at == target
        finally:
            transaction.rollback()  # the trigger and the entry come back with the rollback


def test_expired_cases_are_purged_with_their_evidence_files(
    wiring: Wiring,
    owner_engine: Engine,
    tools: ScreeningTools,
    world: World,
    analyst: Actor,
    clock: Callable[[], datetime],
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    with wiring.sessions.begin() as session:
        screening.run_screening(session, analyst, case_id, tools, clock)
    with wiring.sessions() as session:
        digests = set(session.scalars(select(Evidence.sha256).where(Evidence.case_id == case_id)))
    assert digests
    with owner_engine.begin() as connection:
        connection.execute(
            update(Case)
            .where(Case.id == case_id)
            .values(retention_until=clock().date() - timedelta(days=1))
        )
    dry = retention.purge_expired(
        wiring.sessions, wiring.blobs, clock().date(), clock, dry_run=True
    )
    assert (dry.cases, dry.files) == (1, 0)
    result = retention.purge_expired(wiring.sessions, wiring.blobs, clock().date(), clock)
    assert result.cases == 1
    with wiring.sessions() as session:
        assert session.get(Case, case_id) is None
        still_cited = set(
            session.scalars(select(Evidence.sha256).where(Evidence.sha256.in_(digests)))
        )
        purged = session.scalars(
            select(AuditEntry).where(
                AuditEntry.case_id == case_id, AuditEntry.action == "case.purged"
            )
        )
        assert purged.one().details == {"reason": "retention_expired"}
    for digest in digests - still_cited:
        with pytest.raises(EvidenceIntegrityError, match="missing"):
            wiring.blobs.get(digest)


def test_a_draft_report_says_so_and_shows_rejected_matches_with_their_reasons(
    wiring: Wiring,
    tools: ScreeningTools,
    world: World,
    analyst: Actor,
    clock: Callable[[], datetime],
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    with wiring.sessions.begin() as session:
        screening.run_screening(session, analyst, case_id, tools, clock)
        for match in review.latest_matches(session, analyst, case_id):
            review.decide_match(
                session,
                analyst,
                case_id,
                match.id,
                confirm=match.source == "ua_edr",
                reason="<b>Born 1968</b>; a different person.",
                now=clock(),
            )
    with wiring.sessions.begin() as session:
        html = render_report(
            session,
            analyst,
            case_id,
            wiring.settings.policy,
            language="en",
            fmt="html",
            now=clock(),
            blobs=wiring.blobs,
        ).body.decode()
        pdf = render_report(
            session,
            analyst,
            case_id,
            wiring.settings.policy,
            language="uk",
            fmt="pdf",
            now=clock(),
            blobs=wiring.blobs,
        )
    assert "DRAFT: not approved by a supervisor" in html
    assert "Oksana LISHCHINSKAYA" in html
    assert "&lt;b&gt;Born 1968&lt;/b&gt;" in html  # notes are text, never markup
    assert "No adverse information found." in html
    assert pdf.body.startswith(b"%PDF-")
    assert not pdf.approved


def test_users_are_managed_from_the_command_line(
    database: DatabaseUrls, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VETLAB_DATABASE_URL", database.app)
    monkeypatch.setenv("VETLAB_EVIDENCE_DIR", str(settings.evidence_dir))
    runner = CliRunner()
    name = f"cli-{uuid.uuid4().hex[:8]}"
    added = runner.invoke(cli_app, ["user", "add", name, "--role", "supervisor"])
    assert added.exit_code == 0, added.output
    assert "API key (shown once" in added.output
    rotated = runner.invoke(cli_app, ["user", "rotate-key", name])
    assert "new API key" in rotated.output
    assert runner.invoke(cli_app, ["user", "disable", name]).exit_code == 0
    assert runner.invoke(cli_app, ["user", "enable", name]).exit_code == 0
    verified = runner.invoke(cli_app, ["audit-verify"])
    assert verified.exit_code == 0
    assert '"broken_at": null' in verified.output
    assert runner.invoke(cli_app, ["purge-expired", "--dry-run"]).exit_code == 0


def test_the_demo_screens_all_three_candidates_as_scripted(
    settings: Settings, wiring: Wiring, tmp_path: Path
) -> None:
    outcomes = {outcome.candidate: outcome for outcome in run_demo(settings, tmp_path)}
    assert {key: o.overall for key, o in outcomes.items()} == {
        "lishchynska": "none",
        "ostapchuk": "critical",
        "savchyn": "high",
    }
    assert all(o.unexpected == 0 for o in outcomes.values())
    assert {key: (o.images, o.relevant_images) for key, o in outcomes.items()} == {
        "lishchynska": (1, 0),
        "ostapchuk": (1, 1),
        "savchyn": (1, 1),
    }
    assert {key: (o.connections, o.risk_paths) for key, o in outcomes.items()} == {
        "lishchynska": (5, 0),
        "ostapchuk": (6, 1),  # the sanctioned Russian co-founder of his company
        "savchyn": (9, 1),  # the lawsuit
    }
    reports = [
        f"{key}-{lang}.{fmt}"
        for key in outcomes
        for lang in ("uk", "en")
        for fmt in ("pdf", "html")
    ]
    exports = [
        f"{key}-connections.{suffix}" for key in outcomes for suffix in ("gexf", "maltego.zip")
    ]
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(reports + exports)
    english = (tmp_path / "ostapchuk-en.html").read_text()
    assert "<h2>Connections</h2>" in english
    assert "[sanctioned; hostile state]" in english
    assert make_user(wiring, Role.ANALYST)  # the demo's users did not block new ones
