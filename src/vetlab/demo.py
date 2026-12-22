"""The whole workflow on the fictional world: import, three cases, desk research,
screening, monitoring, page captures, images, review, findings, approval and reports in
both languages.

The synthetic sources run on a loopback port and the real adapters talk to them over
HTTP, so the demo exercises the same code a real screening does. The analyst's decisions
are scripted in the world definition and say so in the audit log's user names. Page
captures need a browser (`uv run playwright install chromium`); without one the demo says
so and carries on without them.
"""

import json
import tempfile
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin

import httpx
from pydantic import SecretStr
from sqlalchemy.orm import Session

from vetlab.core.images import Depicts, Provenance
from vetlab.core.model import ClaimRole
from vetlab.errors import ConflictError, NotFoundError, SourceError
from vetlab.reporting.render import render_pdf
from vetlab.services import (
    captures,
    cases,
    hits,
    identifiers,
    images,
    imports,
    monitoring,
    references,
    review,
    screening,
    searches,
    users,
)
from vetlab.services.cases import ConsentInput, Document, NewCase, NewClaim, NewSubject
from vetlab.services.graph import case_graph, export_graph
from vetlab.services.identifiers import IdentifierKind, NewIdentifier
from vetlab.services.images import NewImage
from vetlab.services.monitoring import FeedConfig, MonitoringConfig, WatchInput
from vetlab.services.presence import website_views
from vetlab.services.reports import render_report
from vetlab.services.searches import LogKind, LogOutcome, NewLogEntry
from vetlab.services.users import Actor, Role
from vetlab.settings import Settings
from vetlab.sources.capture import BrowserCapturer
from vetlab.sources.download import download
from vetlab.sources.images import ImageDownloader
from vetlab.sources.netguard import UrlGuard, loopback
from vetlab.synthetic import images as synthetic_images
from vetlab.synthetic.media import PROFILE_HOST, REFERENCE_TEMPLATE, MediaScript
from vetlab.synthetic.presence import DeskResearch
from vetlab.synthetic.server import HIBP_KEY, RunningServer, serve_in_background
from vetlab.synthetic.world import Candidate, World, build_world
from vetlab.wiring import Wiring, wired

ANALYST = "demo-analyst"
SUPERVISOR = "demo-supervisor"
PURPOSE = (
    "Перевірка кандидата на посаду з доступом до інформації з обмеженим доступом, "
    "за письмовою згодою кандидата."
)
LEGAL_BASIS = (
    "Згода суб'єкта персональних даних (ст. 11 Закону України «Про захист персональних даних»)"
)


@dataclass(frozen=True)
class CaseOutcome:
    candidate: str
    reference: str
    confirmed: int
    rejected: int
    unexpected: int
    discrepancies: int
    findings: int
    overall: str
    reports: list[Path]
    hits: int = 0
    relevant_hits: int = 0
    captures: int = 0
    capture_problem: str | None = None
    images: int = 0
    relevant_images: int = 0
    connections: int = 0  # people, companies and cases in the graph, the candidate included
    risk_paths: int = 0
    exports: list[Path] = field(default_factory=list)
    websites: int = 0  # websites the screening looked up
    accounts: int = 0  # accounts found under the case's usernames
    searches: int = 0  # searches the analyst logged


@dataclass(frozen=True)
class _Monitored:
    hits: int
    relevant: int
    unexpected: int
    captures: int
    problem: str | None


def run_demo(
    settings: Settings, out: Path, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> list[CaseOutcome]:
    world = build_world()
    out.mkdir(parents=True, exist_ok=True)
    with serve_in_background(world, clock) as server:
        demo_settings = settings.model_copy(
            update={
                "companies_house_url": server.companies_house,
                "companies_house_api_key": SecretStr("synthetic"),
                "courtlistener_url": server.courtlistener,
                "courtlistener_token": SecretStr("synthetic"),
                "hibp_url": server.hibp,
                "hibp_api_key": SecretStr(HIBP_KEY),
                "gdelt_url": server.gdelt,
                "telegram_url": server.telegram,
                "wayback_enabled": True,
                "wayback_archive_url": server.wayback,
                "wayback_web_url": server.wayback,
                "wayback_access_key": SecretStr("synthetic"),
                "wayback_secret_key": SecretStr("synthetic"),
                "capture_service_url": None,
                "http_pace": 0.0,
                **server.presence_settings(),
            }
        )
        with wired(demo_settings) as base:
            wiring = _synthetic_wiring(base, world, server)
            _import_world(wiring, server, clock)
            analyst, supervisor = _demo_users(wiring, clock)
            _reference_library(wiring, clock)
            return [
                _run_case(wiring, world, server, candidate, (analyst, supervisor), out, clock)
                for candidate in world.candidates
            ]


def _synthetic_wiring(wiring: Wiring, world: World, server: RunningServer) -> Wiring:
    """Monitoring reads the fictional feeds and channels, and captures and image downloads
    open pages on the fictional sites, which all resolve to the synthetic server and
    nowhere else. The browser runs without its sandbox here because it opens only those
    pages."""

    def resolve(host: str, port: int) -> list[str]:
        return ["127.0.0.1"] if host.endswith(".example") or host == "127.0.0.1" else []

    config = MonitoringConfig(
        feeds=tuple(FeedConfig(f.name, server.feed(f.name, f.kind)) for f in world.media.feeds),
        telegram_channels=world.media.channels,
    )
    guard = UrlGuard(rule=loopback, resolver=resolve, ports=None)
    capturer = BrowserCapturer(
        guard,
        executable_path=wiring.settings.browser_path,
        sandbox=False,
        timeout_s=wiring.settings.capture_timeout_s,
    )
    return replace(
        wiring,
        monitor=replace(wiring.monitor, config=config),
        captures=replace(wiring.captures, capturer=capturer),
        images=replace(wiring.images, downloader=ImageDownloader(guard)),
    )


def _import_world(wiring: Wiring, server: RunningServer, clock: Callable[[], datetime]) -> None:
    with tempfile.TemporaryDirectory() as folder, httpx.Client(timeout=30) as client:
        csv_file = download(
            client,
            server.opensanctions_csv,
            Path(folder),
            source="opensanctions",
            max_bytes=50 * 1024 * 1024,
        )
        zip_file = download(
            client, server.edr_zip, Path(folder), source="ua_edr", max_bytes=50 * 1024 * 1024
        )
        imports.import_opensanctions(wiring.sessions, csv_file.path, clock)
        imports.import_edr(wiring.sessions, zip_file.path, clock)


def _demo_users(wiring: Wiring, clock: Callable[[], datetime]) -> tuple[Actor, Actor]:
    found = []
    with wiring.sessions.begin() as session:
        for name, role in ((ANALYST, Role.ANALYST), (SUPERVISOR, Role.SUPERVISOR)):
            try:
                found.append(users.find_user(session, name))
            except NotFoundError:
                found.append(users.create_user(session, name, role, clock())[0])
    return found[0], found[1]


def _reference_library(wiring: Wiring, clock: Callable[[], datetime]) -> None:
    """The operator's library holds one forged-letter template; only its hashes are kept."""
    name, label, note = REFERENCE_TEMPLATE
    template = synthetic_images.image(name, clock())
    try:
        with wiring.sessions.begin() as session:
            references.add_reference(
                session,
                template.data,
                label=label,
                note=note,
                inspector=wiring.images.inspector,
                now=clock(),
            )
    except ConflictError:
        pass  # added by an earlier run of the demo on this database


def _run_case(
    wiring: Wiring,
    world: World,
    server: RunningServer,
    candidate: Candidate,
    people: tuple[Actor, Actor],
    out: Path,
    clock: Callable[[], datetime],
) -> CaseOutcome:
    analyst, supervisor = people
    policy = wiring.settings.policy
    script = world.media.script(candidate.key)
    profiles = tuple(server.page(PROFILE_HOST, f"/in/{slug}") for slug in script.profiles)
    with wiring.sessions.begin() as session:
        new = _new_case(candidate, clock().date(), script.emails, profiles)
        case_id = cases.create_case(session, analyst, new, clock())
        cases.record_consent(
            session,
            analyst,
            case_id,
            ConsentInput(clock().date(), tuple(policy.consent_scopes), _consent_form(candidate)),
            blobs=wiring.blobs,
            policy=policy,
            now=clock(),
        )
    searched = _desk_research(wiring, analyst, case_id, world.presence.research, candidate, clock)
    with wiring.sessions.begin() as session:
        screening.run_screening(session, analyst, case_id, wiring.tools, clock)
    with wiring.sessions.begin() as session:
        decided = _decide(session, analyst, case_id, candidate, script, clock)
    monitored = _monitor(wiring, analyst, case_id, script, profiles, clock)
    imaged = _images(wiring, analyst, case_id, script, clock)
    with wiring.sessions.begin() as session:
        review.draft_findings(session, analyst, case_id, policy, clock())
    with wiring.sessions.begin() as session:
        cases.approve_case(session, supervisor, case_id, clock())
    with wiring.sessions.begin() as session:
        reports = _write_reports(session, analyst, case_id, wiring, out, candidate.key, clock)
        exports = _write_exports(session, analyst, case_id, wiring, out, candidate.key, clock)
        found = case_graph(session, analyst, case_id, policy, wiring.blobs).graph
        checks = review.latest_checks(session, analyst, case_id)
        matches = review.latest_matches(session, analyst, case_id)
        latest = cases.latest_screening(session, case_id)
        websites = len(website_views(session, case_id, latest.id)) if latest else 0
        findings = review.list_findings(session, analyst, case_id)
        reference = cases.visible_case(session, analyst, case_id).reference
        levels = [policy.level(f.likelihood, f.impact) for f in findings]
        rank = {level.id: index for index, level in enumerate(policy.levels)}
        overall = max(levels, key=lambda level: rank[level.id]).id if levels else "none"
    return CaseOutcome(
        candidate.key,
        reference,
        decided[0],
        decided[1],
        decided[2] + monitored.unexpected,
        sum(1 for check in checks if check.outcome == "discrepancy"),
        len(findings),
        overall,
        reports,
        monitored.hits,
        monitored.relevant,
        monitored.captures,
        monitored.problem,
        len(script.images),
        imaged,
        len(found.nodes),
        len(found.risk_paths()),
        exports,
        websites,
        sum(1 for match in matches if match.target == "account"),
        searched,
    )


def _desk_research(
    wiring: Wiring,
    analyst: Actor,
    case_id: uuid.UUID,
    research: Mapping[str, DeskResearch],
    candidate: Candidate,
    clock: Callable[[], datetime],
) -> int:
    """What the analyst does before the screening: run planned searches by hand and log
    them, and add what they turned up to the case."""
    script = research.get(candidate.key, DeskResearch())
    policy = wiring.settings.policy
    with wiring.sessions.begin() as session:
        for found in script.found:
            new = NewIdentifier(IdentifierKind(found.kind), found.value, found.note)
            identifiers.add_identifier(session, analyst, case_id, new, clock())
        plan = searches.case_plan(session, analyst, case_id, policy)
        groups = {template.id: queries for template, queries in plan.searches.groups}
        for search in script.searches:
            query = next(q for q in groups[search.template] if search.contains in q.text)
            outcome = LogOutcome.RELEVANT if search.relevant else LogOutcome.NOTHING_RELEVANT
            entry = NewLogEntry(
                LogKind.SEARCH, search.engine, outcome, plan_key=query.key, note=search.note
            )
            searches.log_search(session, analyst, case_id, entry, policy, clock())
    return len(script.searches)


def _monitor(
    wiring: Wiring,
    analyst: Actor,
    case_id: uuid.UUID,
    script: MediaScript,
    profiles: tuple[str, ...],
    clock: Callable[[], datetime],
) -> _Monitored:
    """One monitoring run, the scripted decisions on its hits, and the pages worth keeping:
    the profiles the candidate declared and the articles behind hits marked for capture."""
    today = clock().date()
    with wiring.sessions.begin() as session:
        watch = WatchInput(monitoring.MONITOR_SOURCES, 24, today + timedelta(days=30))
        monitoring.set_watch(session, analyst, case_id, watch, wiring.monitor, clock())
        monitoring.run_now(session, analyst, case_id, wiring.monitor, clock)
    # A candidate's own profile is looked up in the archive, not saved to it: a new public
    # copy of personal pages is more than the vetting needs. Articles are saved.
    to_capture = [captures.CaptureRequest(url) for url in profiles]
    relevant = unexpected = total = 0
    with wiring.sessions.begin() as session:
        for hit in hits.list_hits(session, analyst, case_id, "pending"):
            total += 1
            text = f"{hit.title}\n{hit.snippet}"
            scripted = next(
                (h for h in script.hits if h.source == hit.source and h.contains in text), None
            )
            if scripted is None:
                unexpected += 1
            note = scripted.note if scripted else "Демо: згадку не передбачено сценарієм."
            is_relevant = scripted.relevant if scripted else False
            hits.decide_hit(
                session, analyst, case_id, hit.id, relevant=is_relevant, reason=note, now=clock()
            )
            relevant += int(is_relevant)
            if scripted and scripted.capture and hit.url:
                to_capture.append(captures.CaptureRequest(hit.url, hit.id, archive=True))
    saved, problem = 0, None
    for request in to_capture:
        try:
            with wiring.sessions.begin() as session:
                captures.capture_page(session, analyst, case_id, request, wiring.captures, clock())
            saved += 1
        except SourceError as error:
            problem = str(error)
    captures.refresh_archives(wiring.sessions, wiring.captures.wayback, clock)
    return _Monitored(total, relevant, unexpected, saved, problem)


def _images(
    wiring: Wiring,
    analyst: Actor,
    case_id: uuid.UUID,
    script: MediaScript,
    clock: Callable[[], datetime],
) -> int:
    """The scripted images: submitted ones come from the candidate, found ones are
    downloaded from the page of the hit that showed them. Returns how many are relevant."""
    relevant = 0
    for scripted in script.images:
        new = NewImage(
            Provenance(scripted.provenance),
            Depicts(scripted.depicts),
            scripted.note,
            scripted.file_name,
        )
        with wiring.sessions.begin() as session:
            if scripted.via_hit is not None:
                hit = next(
                    h
                    for h in hits.list_hits(session, analyst, case_id)
                    if scripted.via_hit in f"{h.title}\n{h.snippet}" and h.url
                )
                url = urljoin(hit.url or "", f"/media/{scripted.file_name}")
                found = replace(new, source_url=url, hit_id=hit.id)
                image = images.download_image(
                    session, analyst, case_id, found, wiring.images, clock()
                )
            else:
                data = synthetic_images.image(scripted.name, clock()).data
                image = images.add_image(
                    session, analyst, case_id, data, new, wiring.images, clock()
                )
            images.decide_image(
                session,
                analyst,
                case_id,
                image.id,
                relevant=scripted.relevant,
                reason=scripted.reason,
                now=clock(),
            )
        relevant += int(scripted.relevant)
    return relevant


def _new_case(
    candidate: Candidate, today: date, emails: tuple[str, ...], profiles: tuple[str, ...]
) -> NewCase:
    return NewCase(
        position=candidate.position,
        purpose=PURPOSE,
        legal_basis=LEGAL_BASIS,
        retention_until=today + timedelta(days=365),
        subject=NewSubject(
            candidate.surname,
            candidate.given_name,
            candidate.patronymic,
            candidate.surname_latin,
            candidate.given_name_latin,
            candidate.birth_date,
            candidate.citizenships,
            candidate.declared_no_interests,
            emails,
            profiles,
            candidate.usernames,
        ),
        claims=tuple(
            NewClaim(
                claim.organisation,
                claim.country,
                claim.registration_number,
                ClaimRole(claim.role),
                claim.position_title,
                claim.start,
                claim.end,
                claim.website,
            )
            for claim in candidate.claims
        ),
    )


def _consent_form(candidate: Candidate) -> Document:
    html = (
        "<html><body style='font-family: DejaVu Sans'><h1>Згода на перевірку</h1>"
        f"<p>Синтетичний документ для демонстрації: {candidate.given_name_latin} "
        f"{candidate.surname_latin}, вигадана особа.</p></body></html>"
    )
    return Document(render_pdf(html), "application/pdf", "consent.pdf")


def _decide(
    session: Session,
    analyst: Actor,
    case_id: uuid.UUID,
    candidate: Candidate,
    script: MediaScript,
    clock: Callable[[], datetime],
) -> tuple[int, int, int]:
    confirmed = rejected = unexpected = 0
    for match in review.latest_matches(session, analyst, case_id):
        if match.status != "pending":
            continue
        if match.source == "hibp" and script.breach_note:
            confirm, note = True, script.breach_note
        else:
            text = json.dumps(match.record, ensure_ascii=False)
            scripted = next(
                (
                    d
                    for d in candidate.decisions
                    if d.source == match.source and d.record_contains in text
                ),
                None,
            )
            if scripted is None:
                unexpected += 1
                review.decide_match(
                    session,
                    analyst,
                    case_id,
                    match.id,
                    confirm=False,
                    reason="Демо: збіг не передбачено сценарієм; відхилено.",
                    now=clock(),
                )
                continue
            confirm, note = scripted.confirm, scripted.note
        review.decide_match(
            session, analyst, case_id, match.id, confirm=confirm, reason=note, now=clock()
        )
        confirmed += int(confirm)
        rejected += int(not confirm)
    return confirmed, rejected, unexpected


def _write_exports(
    session: Session,
    analyst: Actor,
    case_id: uuid.UUID,
    wiring: Wiring,
    out: Path,
    key: str,
    clock: Callable[[], datetime],
) -> list[Path]:
    """The connections for Gephi and for Maltego, beside the reports."""
    written = []
    for fmt in ("gexf", "maltego"):
        exported = export_graph(
            session, analyst, case_id, wiring.settings.policy, wiring.blobs, fmt=fmt, now=clock()
        )
        path = out / f"{key}-connections.{exported.suffix}"
        path.write_bytes(exported.body)
        written.append(path)
    return written


def _write_reports(
    session: Session,
    analyst: Actor,
    case_id: uuid.UUID,
    wiring: Wiring,
    out: Path,
    key: str,
    clock: Callable[[], datetime],
) -> list[Path]:
    written = []
    for language in ("uk", "en"):
        for fmt in ("pdf", "html"):
            rendered = render_report(
                session,
                analyst,
                case_id,
                wiring.settings.policy,
                language=language,
                fmt=fmt,
                now=clock(),
                blobs=wiring.blobs,
            )
            path = out / f"{key}-{language}.{fmt}"
            path.write_bytes(rendered.body)
            written.append(path)
    return written
