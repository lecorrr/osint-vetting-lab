"""Monitoring, breach exposure and page captures, against the fictional media."""

import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update
from typer.testing import CliRunner

from tests.integration.conftest import DatabaseUrls, FakeCapturer, make_user
from tests.integration.helpers import REGISTER_SCOPES, now, open_case
from vetlab.cli import app as cli_app
from vetlab.db.tables import Capture, Finding, FindingEvidence, Hit, MonitorRun, Watch
from vetlab.errors import (
    ConflictError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
    SourceError,
)
from vetlab.services import captures, cases, hits, monitoring, review, screening
from vetlab.services.captures import CaptureRequest, CaptureTools
from vetlab.services.monitoring import MonitorTools, WatchInput
from vetlab.services.screening import ScreeningTools
from vetlab.services.users import Actor, Role
from vetlab.settings import Settings
from vetlab.sources import gdelt, wayback
from vetlab.sources.capture import PageCapture
from vetlab.sources.http import HttpSource
from vetlab.synthetic.server import RunningServer
from vetlab.synthetic.world import World
from vetlab.wiring import Wiring

pytestmark = pytest.mark.usefixtures("imported")

EVERYTHING = WatchInput(monitoring.MONITOR_SOURCES, 24, now().date() + timedelta(days=30))
ANY_PAGE = CaptureRequest("https://x.example/")
SAVED_PAGE = CaptureRequest("https://x.example/", archive=True)
REASON = "Checked against the register record."


def screened(
    wiring: Wiring,
    analyst: Actor,
    tools: ScreeningTools,
    world: World,
    key: str,
    *,
    confirm: tuple[str, ...] = ("ua_edr",),
    emails: tuple[str, ...] = (),
) -> uuid.UUID:
    """A screened case whose top-level matches from `confirm` sources are confirmed and
    every other match rejected."""
    case_id = open_case(wiring, analyst, world.candidate(key), emails=emails)
    with wiring.sessions.begin() as session:
        screening.run_screening(session, analyst, case_id, tools, now)
    with wiring.sessions.begin() as session:
        for match in review.latest_matches(session, analyst, case_id):
            chosen = match.source in confirm and match.parent_id is None
            review.decide_match(
                session, analyst, case_id, match.id, confirm=chosen, reason=REASON, now=now()
            )
    return case_id


def watched(
    wiring: Wiring, analyst: Actor, case_id: uuid.UUID, monitor: MonitorTools
) -> monitoring.RunSummary:
    with wiring.sessions.begin() as session:
        monitoring.set_watch(session, analyst, case_id, EVERYTHING, monitor, now())
        return monitoring.run_now(session, analyst, case_id, monitor, now)


def case_hits(wiring: Wiring, analyst: Actor, case_id: uuid.UUID) -> list[Hit]:
    with wiring.sessions() as session:
        return hits.list_hits(session, analyst, case_id)


def test_a_run_finds_each_mention_once_and_explains_it(
    wiring: Wiring,
    analyst: Actor,
    tools: ScreeningTools,
    monitor: MonitorTools,
    world: World,
) -> None:
    case_id = screened(wiring, analyst, tools, world, "ostapchuk")
    summary = watched(wiring, analyst, case_id, monitor)
    assert summary.sources == {
        "gdelt": {"status": "ok", "items": 2, "hits": 2},
        "feeds": {"status": "ok", "items": 5, "hits": 1},
        "telegram": {"status": "ok", "items": 3, "hits": 2},
    }
    found = {(h.source, h.band, h.target) for h in case_hits(wiring, analyst, case_id)}
    assert found == {
        ("telegram", "strong", "person"),  # full name next to his company
        ("telegram", "weak", "person"),  # "Т. Остапчук"
        ("feeds", "possible", "organisation"),  # the company alone
        ("gdelt", "possible", "person"),  # the article and the namesake footballer
    }
    assert summary.to_review == 4
    with wiring.sessions.begin() as session:
        again = monitoring.run_now(session, analyst, case_id, monitor, now)
    assert again.new_hits == 0
    with wiring.sessions() as session:
        runs = hits.list_runs(session, analyst, case_id)
    assert len(runs) == 2
    assert runs[1].period_from < runs[0].period_to  # the windows overlap


def test_a_failing_source_is_recorded_and_the_others_still_run(
    wiring: Wiring,
    analyst: Actor,
    tools: ScreeningTools,
    monitor: MonitorTools,
    world: World,
    clients: Callable[..., HttpSource],
) -> None:
    broken = replace(monitor, gdelt=gdelt.Gdelt(clients(gdelt.SOURCE, "http://127.0.0.1:9")))
    case_id = screened(wiring, analyst, tools, world, "savchyn", confirm=())
    summary = watched(wiring, analyst, case_id, broken)
    assert summary.sources["gdelt"]["status"] == "failed"
    assert summary.sources["feeds"]["status"] == "ok"
    assert [h.source for h in case_hits(wiring, analyst, case_id)] == ["feeds"]


@pytest.mark.parametrize(
    ("data", "error", "message"),
    [
        (WatchInput((), 24, now().date()), InvalidInputError, "at least one"),
        (WatchInput(("twitter",), 24, now().date()), InvalidInputError, "not a monitoring"),
        (WatchInput(("gdelt",), 0, now().date()), InvalidInputError, "interval"),
        (WatchInput(("gdelt",), 24, now().date() - timedelta(days=1)), InvalidInputError, "end"),
        (WatchInput(("gdelt",), 24, now().date() + timedelta(days=400)), InvalidInputError, "end"),
    ],
)
def test_a_watch_is_validated(
    wiring: Wiring,
    analyst: Actor,
    monitor: MonitorTools,
    world: World,
    data: WatchInput,
    error: type[Exception],
    message: str,
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    with wiring.sessions.begin() as session, pytest.raises(error, match=message):
        monitoring.set_watch(session, analyst, case_id, data, monitor, now())


def test_a_watch_needs_the_media_consent_and_a_configured_source(
    wiring: Wiring, analyst: Actor, monitor: MonitorTools, world: World
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"), REGISTER_SCOPES)
    with wiring.sessions.begin() as session, pytest.raises(ForbiddenError, match="consent"):
        monitoring.set_watch(session, analyst, case_id, EVERYTHING, monitor, now())
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    bare = replace(monitor, telegram=None)
    with wiring.sessions.begin() as session, pytest.raises(ConflictError, match="configured"):
        monitoring.set_watch(session, analyst, case_id, EVERYTHING, bare, now())
    with wiring.sessions.begin() as session:
        assert monitoring.get_watch(session, analyst, case_id) is None
        with pytest.raises(ConflictError, match="no active watch"):
            monitoring.run_now(session, analyst, case_id, monitor, now)


def test_due_watches_run_and_stop_by_themselves(
    wiring: Wiring, analyst: Actor, monitor: MonitorTools, world: World
) -> None:
    due = open_case(wiring, analyst, world.candidate("lishchynska"))
    ended = open_case(wiring, analyst, world.candidate("lishchynska"))
    withdrawn = open_case(wiring, analyst, world.candidate("lishchynska"))
    for case_id in (due, ended, withdrawn):
        with wiring.sessions.begin() as session:
            monitoring.set_watch(session, analyst, case_id, EVERYTHING, monitor, now())
    with wiring.sessions.begin() as session:
        session.execute(
            update(Watch).where(Watch.case_id == ended).values(ends_on=now().date() - timedelta(1))
        )
        # Stop the watches of other tests' cases running here.
        session.execute(
            update(Watch)
            .where(Watch.case_id.not_in([due, ended, withdrawn]))
            .values(next_run_at=now() + timedelta(days=1))
        )
        cases.withdraw_consent(session, analyst, withdrawn, now())
    summaries = {s.case_id: s for s in monitoring.run_due(wiring.sessions, monitor, now)}
    assert set(summaries) == {due, ended}
    assert summaries[due].run_id is not None
    assert summaries[ended].stopped == "ended"
    with wiring.sessions() as session:
        watches = {w.case_id: w for w in session.scalars(select(Watch))}
    assert watches[withdrawn].stopped_reason == "consent_withdrawn"
    assert watches[due].next_run_at > now() + timedelta(hours=23)
    assert monitoring.run_due(wiring.sessions, monitor, now) == []


def test_a_broken_case_does_not_stop_the_others(
    wiring: Wiring, analyst: Actor, monitor: MonitorTools, world: World
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    with wiring.sessions.begin() as session:
        monitoring.set_watch(session, analyst, case_id, EVERYTHING, monitor, now())
        session.execute(
            update(Watch)
            .where(Watch.case_id != case_id)
            .values(next_run_at=now() + timedelta(days=1))
        )

    def failing(*args: object) -> monitoring.RunSummary:
        raise RuntimeError("a bug")

    original = monitoring._run
    monitoring._run = failing  # type: ignore[assignment]
    try:
        summaries = monitoring.run_due(wiring.sessions, monitor, now)
    finally:
        monitoring._run = original
    assert [(s.case_id, s.stopped) for s in summaries] == [(case_id, "error")]
    with wiring.sessions() as session:
        assert session.get_one(Watch, case_id).next_run_at > now()


def test_a_second_run_of_the_same_case_waits_for_the_first(
    wiring: Wiring, analyst: Actor, monitor: MonitorTools, world: World
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    with wiring.sessions.begin() as session:
        monitoring.set_watch(session, analyst, case_id, EVERYTHING, monitor, now())
    with wiring.sessions.begin() as holding:
        holding.scalars(select(Watch).where(Watch.case_id == case_id).with_for_update()).one()
        with (
            wiring.sessions.begin() as session,
            pytest.raises(ConflictError, match="already in progress"),
        ):
            monitoring.run_now(session, analyst, case_id, monitor, now)


def test_hits_are_decided_with_reasons_and_alerts_follow_access(
    wiring: Wiring,
    analyst: Actor,
    supervisor: Actor,
    tools: ScreeningTools,
    monitor: MonitorTools,
    world: World,
) -> None:
    case_id = screened(wiring, analyst, tools, world, "ostapchuk")
    watched(wiring, analyst, case_id, monitor)
    stranger = make_user(wiring, Role.ANALYST)[0]
    with wiring.sessions() as session:
        mine = [h for h, _ in hits.alerts(session, analyst) if h.case_id == case_id]
        assert len(mine) == 4
        assert all(h.band in ("strong", "possible") for h in mine)
        assert not [h for h, _ in hits.alerts(session, stranger) if h.case_id == case_id]
        assert len([h for h, _ in hits.alerts(session, supervisor) if h.case_id == case_id]) == 4
        with pytest.raises(InvalidInputError, match="status"):
            hits.list_hits(session, analyst, case_id, "maybe")
    first = mine[0]
    with wiring.sessions.begin() as session:
        with pytest.raises(InvalidInputError, match="reason"):
            hits.decide_hit(
                session, analyst, case_id, first.id, relevant=True, reason="ok", now=now()
            )
        other = open_case(wiring, analyst, world.candidate("lishchynska"))
        with pytest.raises(NotFoundError):
            hits.decide_hit(
                session, analyst, other, first.id, relevant=True, reason=REASON, now=now()
            )
        decided = hits.decide_hit(
            session, analyst, case_id, first.id, relevant=False, reason=REASON, now=now()
        )
        assert decided.status == "irrelevant"
    with wiring.sessions() as session:
        assert len(hits.list_hits(session, analyst, case_id, "pending")) == 4


def test_approval_waits_for_every_hit_and_then_stops_the_watch(
    wiring: Wiring,
    analyst: Actor,
    supervisor: Actor,
    tools: ScreeningTools,
    monitor: MonitorTools,
    capture_tools: CaptureTools,
    world: World,
) -> None:
    case_id = screened(wiring, analyst, tools, world, "ostapchuk")
    watched(wiring, analyst, case_id, monitor)
    with wiring.sessions.begin() as session, pytest.raises(ConflictError, match="hits still wait"):
        cases.approve_case(session, supervisor, case_id, now())
    article = next(h for h in case_hits(wiring, analyst, case_id) if "drone-parts" in h.title)
    with wiring.sessions.begin() as session:
        for found in hits.list_hits(session, analyst, case_id, "pending"):
            hits.decide_hit(
                session,
                analyst,
                case_id,
                found.id,
                relevant=found.id == article.id,
                reason=REASON,
                now=now(),
            )
    assert article.url is not None
    with wiring.sessions.begin() as session:
        saved = captures.capture_page(
            session,
            analyst,
            case_id,
            CaptureRequest(article.url, article.id, archive=True),
            capture_tools,
            now(),
        )
        review.draft_findings(session, analyst, case_id, wiring.settings.policy, now())
    with wiring.sessions() as session:
        finding = session.scalars(select(Finding).where(Finding.hit_id == article.id)).one()
        cited = set(
            session.scalars(
                select(FindingEvidence.evidence_id).where(FindingEvidence.finding_id == finding.id)
            )
        )
    assert finding.category == "adverse_media"
    assert finding.reliability == "C"
    assert cited == {article.evidence_id, saved.screenshot_id}
    with wiring.sessions.begin() as session:
        cases.approve_case(session, supervisor, case_id, now())
    with wiring.sessions() as session:
        assert session.get_one(Watch, case_id).stopped_reason == "case_approved"


def test_declared_addresses_are_checked_for_breaches(
    wiring: Wiring, analyst: Actor, breach_tools: ScreeningTools, world: World
) -> None:
    case_id = screened(
        wiring,
        analyst,
        breach_tools,
        world,
        "savchyn",
        confirm=("hibp",),
        emails=("v.savchyn@mail.example",),
    )
    with wiring.sessions.begin() as session:
        latest = cases.latest_screening(session, case_id)
        assert latest is not None
        assert latest.sources["hibp"] == {"status": "ok", "matches": 1}
        [breach] = [
            m for m in review.latest_matches(session, analyst, case_id) if m.source == "hibp"
        ]
        assert (breach.target, breach.band, breach.record_ref) == (
            "email",
            "strong",
            "v.savchyn@mail.example",
        )
        assert [b["name"] for b in breach.record["breaches"]] == ["VyshyvankaMarket", "PasteBay"]
        review.draft_findings(session, analyst, case_id, wiring.settings.policy, now())
        drafted = session.scalars(select(Finding).where(Finding.match_id == breach.id)).one()
    assert drafted.category == "security_hygiene"
    assert "two-factor" in drafted.statement_en


def test_breaches_are_skipped_without_addresses_or_a_key(
    wiring: Wiring,
    analyst: Actor,
    tools: ScreeningTools,
    breach_tools: ScreeningTools,
    world: World,
) -> None:
    for chosen, emails, reason in (
        (breach_tools, (), "no_emails"),
        (tools, ("v.savchyn@mail.example",), "not_configured"),
    ):
        case_id = open_case(wiring, analyst, world.candidate("savchyn"), emails=emails)
        with wiring.sessions.begin() as session:
            screening_id = screening.run_screening(session, analyst, case_id, chosen, now)
            latest = cases.latest_screening(session, case_id)
            assert latest is not None
            assert latest.id == screening_id
            assert latest.sources["hibp"] == {"status": "skipped", "reason": reason}


def test_pages_are_saved_within_the_consent_with_an_archive_copy(
    wiring: Wiring,
    analyst: Actor,
    capture_tools: CaptureTools,
    server: RunningServer,
    world: World,
) -> None:
    profile = server.page("profiles.example", "/in/veronika-savchyn")
    narrow = open_case(wiring, analyst, world.candidate("savchyn"), REGISTER_SCOPES)
    with wiring.sessions.begin() as session, pytest.raises(ForbiddenError, match="web pages"):
        captures.capture_page(
            session, analyst, narrow, CaptureRequest(profile), capture_tools, now()
        )
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    with wiring.sessions.begin() as session:
        looked_up = captures.capture_page(
            session, analyst, case_id, CaptureRequest(profile), capture_tools, now()
        )
        assert looked_up.archive_state == "existing"  # a profile is not saved unasked
        saved = captures.capture_page(
            session, analyst, case_id, CaptureRequest(profile, archive=True), capture_tools, now()
        )
        assert (saved.archive_state, saved.archive_job is not None) == ("pending", True)
        with pytest.raises(NotFoundError, match="hit"):
            captures.capture_page(
                session,
                analyst,
                case_id,
                CaptureRequest(profile, uuid.uuid4()),
                capture_tools,
                now(),
            )
    assert captures.refresh_archives(wiring.sessions, capture_tools.wayback, now) >= 1
    with wiring.sessions() as session:
        rows = {row.id: row for row in captures.list_captures(session, analyst, case_id)}
    assert rows[looked_up.id].archive_url is not None
    row = rows[saved.id]
    assert row.archive_state == "saved"
    assert row.archive_url is not None
    assert row.archive_url.endswith(f"/{profile}")
    assert isinstance(capture_tools.capturer, FakeCapturer)
    assert capture_tools.capturer.urls == [profile, profile]


@pytest.mark.parametrize(
    ("path", "state"), [("/in/veronika-savchyn", "existing"), ("/news/polissia-double", "none")]
)
def test_without_keys_the_archive_s_newest_copy_is_recorded(
    wiring: Wiring,
    analyst: Actor,
    capture_tools: CaptureTools,
    server: RunningServer,
    world: World,
    clients: Callable[..., HttpSource],
    path: str,
    state: str,
) -> None:
    archive = wayback.Wayback(
        clients(wayback.SOURCE),
        can_save=False,
        archive_url=server.wayback,
        web_url=server.wayback,
    )
    keyless = replace(capture_tools, wayback=archive)
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    url = server.page("profiles.example", path)
    with wiring.sessions.begin() as session:
        saved = captures.capture_page(
            session, analyst, case_id, CaptureRequest(url, archive=True), keyless, now()
        )
    assert saved.archive_state == state
    assert (saved.archive_url is not None) == (state == "existing")
    assert saved.archive_note == "saving needs Save Page Now keys"


def test_capture_problems_are_reported_not_hidden(
    wiring: Wiring, analyst: Actor, capture_tools: CaptureTools, world: World
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    with wiring.sessions.begin() as session, pytest.raises(ConflictError, match="not configured"):
        captures.capture_page(
            session,
            analyst,
            case_id,
            ANY_PAGE,
            replace(capture_tools, capturer=None),
            now(),
        )

    class Failing(FakeCapturer):
        def capture(self, url: str) -> PageCapture:
            raise SourceError("web_capture", "timed out")

    failing = replace(capture_tools, capturer=Failing(), wayback=None)
    with wiring.sessions.begin() as session, pytest.raises(SourceError, match="timed out"):
        captures.capture_page(session, analyst, case_id, ANY_PAGE, failing, now())
    plain = replace(capture_tools, wayback=None)
    with wiring.sessions.begin() as session:
        saved = captures.capture_page(session, analyst, case_id, ANY_PAGE, plain, now())
    assert saved.archive_state == "none"


def test_archive_jobs_that_never_finish_are_given_up(
    wiring: Wiring, analyst: Actor, capture_tools: CaptureTools, world: World
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    with wiring.sessions.begin() as session:
        saved = captures.capture_page(session, analyst, case_id, SAVED_PAGE, capture_tools, now())
        saved.archive_job = "spn2-unknown-job"
    with wiring.sessions.begin() as session:
        session.execute(
            update(Capture)
            .where(Capture.archive_state == "pending", Capture.id != saved.id)
            .values(archive_state="failed", archive_job=None)
        )

    def later() -> datetime:
        return now() + timedelta(days=3)

    assert captures.refresh_archives(wiring.sessions, capture_tools.wayback, later) == 1
    with wiring.sessions() as session:
        row = session.get_one(Capture, saved.id)
    assert (row.archive_state, row.archive_job) == ("failed", None)
    assert captures.refresh_archives(wiring.sessions, None, now) == 0


def test_runs_record_their_window(
    wiring: Wiring, analyst: Actor, monitor: MonitorTools, world: World
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    summary = watched(wiring, analyst, case_id, monitor)
    with wiring.sessions() as session:
        run = session.get_one(MonitorRun, summary.run_id)
    # Compared in UTC: the database hands back its own zone, where a day can be 23 hours.
    span = run.period_to.astimezone(UTC) - run.period_from.astimezone(UTC)
    assert span == monitoring.FIRST_LOOKBACK
    with wiring.sessions.begin() as session:
        stopped = monitoring.stop_watch(session, analyst, case_id, now())
        assert stopped.stopped_reason == "stopped_by_analyst"
        with pytest.raises(ConflictError):
            monitoring.stop_watch(session, analyst, case_id, now())


def test_the_timer_command_runs_due_watches_and_settles_archive_copies(
    *,
    database: DatabaseUrls,
    settings: Settings,
    server: RunningServer,
    wiring: Wiring,
    analyst: Actor,
    monitor: MonitorTools,
    capture_tools: CaptureTools,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    with wiring.sessions.begin() as session:
        monitoring.set_watch(session, analyst, case_id, EVERYTHING, monitor, now())
        captures.capture_page(session, analyst, case_id, SAVED_PAGE, capture_tools, now())
        reference = cases.visible_case(session, analyst, case_id).reference
        session.execute(
            update(Watch)
            .where(Watch.case_id != case_id)
            .values(next_run_at=now() + timedelta(days=1))
        )
    for name, value in {
        "VETLAB_DATABASE_URL": database.app,
        "VETLAB_EVIDENCE_DIR": str(settings.evidence_dir),
        "VETLAB_GDELT_URL": server.gdelt,
        "VETLAB_TELEGRAM_URL": server.telegram,
        "VETLAB_WAYBACK_ARCHIVE_URL": server.wayback,
        "VETLAB_WAYBACK_WEB_URL": server.wayback,
        "VETLAB_WAYBACK_ACCESS_KEY": "a",
        "VETLAB_WAYBACK_SECRET_KEY": "b",
        "VETLAB_HTTP_PACE": "0",
    }.items():
        monkeypatch.setenv(name, value)
    result = CliRunner().invoke(cli_app, ["monitor", "run-due"])
    assert result.exit_code == 0, result.output
    assert f"{reference}: ran, 1 new hits, 1 to review" in result.output
    assert "archive copies settled" in result.output
    with wiring.sessions() as session:
        [saved] = captures.list_captures(session, analyst, case_id)
    assert saved.archive_state == "saved"

    def stop(seconds: float) -> None:
        raise SystemExit(0)

    monkeypatch.setattr("vetlab.cli.time.sleep", stop)
    looping = CliRunner().invoke(cli_app, ["monitor", "run-due", "--every", "3600"])
    assert looping.exit_code == 0, looping.output
    assert "0 watches, 0 archive copies settled" in looping.output


@pytest.mark.parametrize(
    ("answer", "state_now", "state_later"),
    [
        (httpx.Response(404), "pending", "failed"),
        (httpx.Response(200, json={"status": "pending"}), "pending", "failed"),
        (httpx.Response(200, json={"status": "error", "message": "blocked"}), "failed", "failed"),
    ],
)
def test_archive_jobs_wait_a_while_before_they_are_given_up(
    wiring: Wiring,
    analyst: Actor,
    capture_tools: CaptureTools,
    world: World,
    answer: httpx.Response,
    state_now: str,
    state_later: str,
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    with wiring.sessions.begin() as session:
        saved = captures.capture_page(session, analyst, case_id, SAVED_PAGE, capture_tools, now())
        session.execute(
            update(Capture)
            .where(Capture.archive_state == "pending", Capture.id != saved.id)
            .values(archive_state="failed", archive_job=None)
        )
    client = httpx.Client(transport=httpx.MockTransport(lambda request: answer))
    archive = wayback.Wayback(
        HttpSource(client, source=wayback.SOURCE, min_interval_s=0, max_attempts=1),
        can_save=True,
    )
    try:
        captures.refresh_archives(wiring.sessions, archive, now)
        with wiring.sessions() as session:
            assert session.get_one(Capture, saved.id).archive_state == state_now
        captures.refresh_archives(wiring.sessions, archive, lambda: now() + timedelta(days=3))
        with wiring.sessions() as session:
            assert session.get_one(Capture, saved.id).archive_state == state_later
    finally:
        client.close()
