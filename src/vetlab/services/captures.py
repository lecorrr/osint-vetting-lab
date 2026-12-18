"""Saving public pages as evidence: a profile the candidate declared, an article a hit
points at, any page the analyst needs to keep as it was on the day.

The capture is the screenshot and the HTML, hashed into the evidence store like every
other piece of evidence. The Wayback Machine's newest copy of the page is looked up as well.
Asking the archive to save a new copy is a separate choice per capture: that copy is
independent of the employer, which matters if the page changes and is disputed, but it is
public and permanent. It suits a news article; it does not suit a candidate's own profile.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from vetlab.blobs import BlobStore
from vetlab.core.risk import Policy
from vetlab.db.engine import SessionFactory
from vetlab.db.tables import Capture, Hit
from vetlab.errors import ConflictError, ForbiddenError, NotFoundError, SourceError
from vetlab.services import audit
from vetlab.services.cases import active_consent, editable_case, visible_case
from vetlab.services.evidence import EvidenceWriter
from vetlab.services.users import Actor
from vetlab.sources.capture import SOURCE as WEB_CAPTURE
from vetlab.sources.capture import Capturer, PageCapture
from vetlab.sources.wayback import Wayback

ARCHIVE_GIVE_UP = timedelta(days=2)


@dataclass(frozen=True)
class CaptureTools:
    blobs: BlobStore
    policy: Policy
    capturer: Capturer | None
    wayback: Wayback | None


@dataclass(frozen=True)
class _Archive:
    state: str  # none, existing, pending, saved, failed
    job: str | None = None
    url: str | None = None
    at: datetime | None = None
    note: str | None = None


@dataclass(frozen=True)
class CaptureRequest:
    url: str
    hit_id: uuid.UUID | None = None
    archive: bool = False  # ask the Wayback Machine for a new public copy


def capture_page(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    request: CaptureRequest,
    tools: CaptureTools,
    now: datetime,
) -> Capture:
    """Check, capture and record in one transaction; for the CLI and the demo."""
    capturer = check_capture(session, actor, case_id, tools, request.hit_id)
    page = capturer.capture(request.url)
    return record_capture(session, actor, case_id, page, request, tools, now)


def check_capture(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    tools: CaptureTools,
    hit_id: uuid.UUID | None = None,
) -> Capturer:
    """Whether this actor may save a page for this case now. The API calls this before
    opening the browser, so that no transaction stays open while a page loads."""
    case = editable_case(session, actor, case_id)
    scope = tools.policy.source(WEB_CAPTURE).consent_scope
    if scope not in active_consent(session, case.id).scopes:
        raise ForbiddenError("the consent does not cover saving web pages")
    if hit_id is not None:
        hit = session.get(Hit, hit_id)
        if hit is None or hit.case_id != case.id:
            raise NotFoundError("no such hit in this case")
    if tools.capturer is None:
        raise ConflictError("page capture is not configured on this server")
    return tools.capturer


def record_capture(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    page: PageCapture,
    request: CaptureRequest,
    tools: CaptureTools,
    now: datetime,
) -> Capture:
    hit_id = request.hit_id
    check_capture(session, actor, case_id, tools, hit_id)
    writer = EvidenceWriter(session, tools.blobs, case_id)
    screenshot = writer.write(
        page.screenshot_png,
        media_type="image/png",
        kind="page_screenshot",
        source=WEB_CAPTURE,
        locator=page.final_url,
        retrieved_at=page.captured_at,
        description="Screenshot of a web page",
    )
    html = writer.write(
        page.html,
        media_type="text/html",
        kind="page_html",
        source=WEB_CAPTURE,
        locator=page.final_url,
        retrieved_at=page.captured_at,
        description="Web page as rendered",
    )
    archive = _archive(tools.wayback, page.final_url, save=request.archive)
    capture = Capture(
        id=uuid.uuid4(),
        case_id=case_id,
        url=page.requested_url,
        final_url=page.final_url,
        title=page.title,
        http_status=page.status,
        complete=page.complete,
        truncated=page.truncated,
        refused_requests=len(page.blocked),
        screenshot_id=screenshot,
        html_id=html,
        hit_id=hit_id,
        archive_state=archive.state,
        archive_job=archive.job,
        archive_url=archive.url,
        archived_at=archive.at,
        archive_note=archive.note,
        requested_by=actor.id,
        captured_at=page.captured_at,
    )
    session.add(capture)
    session.flush()
    audit.append(
        session,
        actor_id=actor.id,
        action="page.captured",
        case_id=case_id,
        details={
            "capture_id": str(capture.id),
            "url": page.final_url,
            "archive": archive.state,
            "archive_requested": request.archive,
        },
        now=now,
    )
    return capture


def _archive(wayback: Wayback | None, url: str, *, save: bool) -> _Archive:
    if wayback is None:
        return _Archive("none")
    try:
        if save and wayback.can_save:
            return _Archive("pending", job=wayback.save(url))
        closest, _ = wayback.closest(url)
    except SourceError as error:
        return _Archive("failed", note=str(error)[:500])
    unsaved = "saving needs Save Page Now keys" if save else None
    if closest is None:
        return _Archive("none", note=unsaved or "no copy in the archive")
    return _Archive("existing", url=closest.url, at=closest.archived_at, note=unsaved)


def list_captures(session: Session, actor: Actor, case_id: uuid.UUID) -> list[Capture]:
    case = visible_case(session, actor, case_id)
    return list(
        session.scalars(
            select(Capture).where(Capture.case_id == case.id).order_by(Capture.captured_at)
        )
    )


def refresh_archives(
    sessions: SessionFactory,
    wayback: Wayback | None,
    clock: Callable[[], datetime],
    limit: int = 50,
) -> int:
    """Fetch the result of archive jobs started earlier; returns how many finished."""
    if wayback is None:
        return 0
    finished = 0
    with sessions.begin() as session:
        pending = session.scalars(
            select(Capture)
            .where(Capture.archive_state == "pending")
            .order_by(Capture.captured_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()
        for capture in pending:
            finished += _settle(capture, wayback, clock())
    return finished


def _settle(capture: Capture, wayback: Wayback, now: datetime) -> int:
    try:
        status = wayback.status(capture.archive_job or "")
    except SourceError as error:
        status_note = str(error)[:500]
        if now - capture.captured_at < ARCHIVE_GIVE_UP:
            return 0
        capture.archive_state, capture.archive_job, capture.archive_note = (
            "failed",
            None,
            status_note,
        )
        return 1
    if status.state == "pending":
        if now - capture.captured_at < ARCHIVE_GIVE_UP:
            return 0
        capture.archive_state, capture.archive_note = "failed", "the archive never finished"
    elif status.state == "success" and status.archived is not None:
        capture.archive_state = "saved"
        capture.archive_url = status.archived.url
        capture.archived_at = status.archived.archived_at
    else:
        capture.archive_state, capture.archive_note = "failed", (status.message or "")[:500]
    capture.archive_job = None
    return 1
