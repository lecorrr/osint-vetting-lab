"""The /v1 routes for monitoring and page captures.

Both reach the outside world on request, so both are rate-limited per user, and a capture
opens the browser outside any database transaction: the permission check runs first in
one transaction, the evidence is written in another.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from vetlab.api import schemas
from vetlab.api.routes import ActorDep, ClockDep, LimiterDep, WiringDep
from vetlab.db.tables import Capture, Hit, Watch
from vetlab.errors import NotFoundError
from vetlab.services import captures, hits, monitoring

router = APIRouter(prefix="/v1")


@router.get("/cases/{case_id}/watch")
def get_watch(case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep) -> schemas.WatchOut:
    with wiring.sessions() as session:
        watch = monitoring.get_watch(session, actor, case_id)
        if watch is None:
            raise NotFoundError("the case has no watch")
        return _watch_out(watch)


@router.put("/cases/{case_id}/watch")
def set_watch(
    case_id: uuid.UUID, body: schemas.WatchIn, actor: ActorDep, wiring: WiringDep, clock: ClockDep
) -> schemas.WatchOut:
    data = monitoring.WatchInput(tuple(body.sources), body.interval_hours, body.ends_on)
    with wiring.sessions.begin() as session:
        return _watch_out(
            monitoring.set_watch(session, actor, case_id, data, wiring.monitor, clock())
        )


@router.delete("/cases/{case_id}/watch", status_code=status.HTTP_204_NO_CONTENT)
def stop_watch(case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep, clock: ClockDep) -> Response:
    with wiring.sessions.begin() as session:
        monitoring.stop_watch(session, actor, case_id, clock())
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/cases/{case_id}/watch/runs", status_code=status.HTTP_201_CREATED)
def run_watch(
    case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep, clock: ClockDep, limiter: LimiterDep
) -> schemas.RunOut:
    limiter.check(f"monitoring:{actor.id}")
    with wiring.sessions.begin() as session:
        summary = monitoring.run_now(session, actor, case_id, wiring.monitor, clock)
    return schemas.RunOut(
        run_id=summary.run_id,
        new_hits=summary.new_hits,
        to_review=summary.to_review,
        sources={key: dict(value) for key, value in summary.sources.items()},
        stopped=summary.stopped,
    )


@router.get("/cases/{case_id}/hits")
def list_hits(
    case_id: uuid.UUID,
    actor: ActorDep,
    wiring: WiringDep,
    hit_status: Annotated[str | None, Query(alias="status")] = None,
) -> list[schemas.HitOut]:
    with wiring.sessions() as session:
        return [_hit_out(hit) for hit in hits.list_hits(session, actor, case_id, hit_status)]


@router.post("/cases/{case_id}/hits/{hit_id}/decision")
def decide_hit(
    case_id: uuid.UUID,
    hit_id: uuid.UUID,
    body: schemas.HitDecisionIn,
    actor: ActorDep,
    wiring: WiringDep,
    clock: ClockDep,
) -> schemas.HitOut:
    with wiring.sessions.begin() as session:
        hit = hits.decide_hit(
            session,
            actor,
            case_id,
            hit_id,
            relevant=body.relevant,
            reason=body.reason,
            now=clock(),
        )
        return _hit_out(hit)


@router.get("/alerts")
def list_alerts(actor: ActorDep, wiring: WiringDep) -> list[schemas.AlertOut]:
    with wiring.sessions() as session:
        return [
            schemas.AlertOut(
                **_hit_out(hit).model_dump(), case_id=hit.case_id, case_reference=reference
            )
            for hit, reference in hits.alerts(session, actor)
        ]


@router.post("/cases/{case_id}/captures", status_code=status.HTTP_201_CREATED)
def capture_page(
    case_id: uuid.UUID,
    body: schemas.CaptureIn,
    actor: ActorDep,
    wiring: WiringDep,
    clock: ClockDep,
    limiter: LimiterDep,
) -> schemas.CaptureOut:
    limiter.check(f"capture:{actor.id}")
    request = captures.CaptureRequest(body.url, body.hit_id, body.archive)
    with wiring.sessions.begin() as session:
        capturer = captures.check_capture(session, actor, case_id, wiring.captures, body.hit_id)
    page = capturer.capture(body.url)
    with wiring.sessions.begin() as session:
        capture = captures.record_capture(
            session, actor, case_id, page, request, wiring.captures, clock()
        )
        return _capture_out(capture)


@router.get("/cases/{case_id}/captures")
def list_captures(
    case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep
) -> list[schemas.CaptureOut]:
    with wiring.sessions() as session:
        return [_capture_out(c) for c in captures.list_captures(session, actor, case_id)]


def _watch_out(watch: Watch) -> schemas.WatchOut:
    return schemas.WatchOut(
        sources=list(watch.sources),
        interval_hours=watch.interval_hours,
        ends_on=watch.ends_on,
        active=watch.active,
        next_run_at=watch.next_run_at,
        last_run_at=watch.last_run_at,
        stopped_reason=watch.stopped_reason,
    )


def _hit_out(hit: Hit) -> schemas.HitOut:
    return schemas.HitOut(
        id=hit.id,
        source=hit.source,
        item_ref=hit.item_ref,
        url=hit.url,
        title=hit.title,
        published_at=hit.published_at,
        snippet=hit.snippet,
        target=hit.target,
        matched=hit.matched,
        score=float(hit.score),
        band=hit.band,
        reasons=hit.reasons,
        evidence_id=hit.evidence_id,
        status=hit.status,
        decided_by=hit.decided_by,
        decided_at=hit.decided_at,
        decision_note=hit.decision_note,
    )


def _capture_out(capture: Capture) -> schemas.CaptureOut:
    return schemas.CaptureOut(
        id=capture.id,
        url=capture.url,
        final_url=capture.final_url,
        title=capture.title,
        http_status=capture.http_status,
        complete=capture.complete,
        truncated=capture.truncated,
        refused_requests=capture.refused_requests,
        screenshot_id=capture.screenshot_id,
        html_id=capture.html_id,
        hit_id=capture.hit_id,
        archive_state=capture.archive_state,
        archive_url=capture.archive_url,
        archived_at=capture.archived_at,
        archive_note=capture.archive_note,
        captured_at=capture.captured_at,
    )
