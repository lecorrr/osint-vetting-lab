"""The analyst's part of monitoring: judging hits, and the alerts that ask them to.

A hit is relevant when it is about the candidate (or their organisation) and bears on the
vetting; irrelevant when it is about someone else or says nothing of concern. Either way
the reason is written down, and both appear in the report. Alerts are the hits still
waiting for a decision whose match is strong or possible.
"""

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from vetlab.db.tables import Case, Hit, MonitorRun
from vetlab.errors import InvalidInputError, NotFoundError
from vetlab.services import audit
from vetlab.services.cases import editable_case, visible_case
from vetlab.services.monitoring import ALERT_BANDS
from vetlab.services.review import MIN_REASON
from vetlab.services.users import Actor

HIT_STATUSES = ("pending", "relevant", "irrelevant")


def list_hits(
    session: Session, actor: Actor, case_id: uuid.UUID, status: str | None = None
) -> list[Hit]:
    case = visible_case(session, actor, case_id)
    query = select(Hit).where(Hit.case_id == case.id)
    if status is not None:
        if status not in HIT_STATUSES:
            raise InvalidInputError(f"status must be one of {', '.join(HIT_STATUSES)}")
        query = query.where(Hit.status == status)
    return list(session.scalars(query.order_by(Hit.published_at.desc().nulls_last(), Hit.title)))


def list_runs(session: Session, actor: Actor, case_id: uuid.UUID) -> list[MonitorRun]:
    case = visible_case(session, actor, case_id)
    return list(
        session.scalars(
            select(MonitorRun).where(MonitorRun.case_id == case.id).order_by(MonitorRun.started_at)
        )
    )


def decide_hit(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    hit_id: uuid.UUID,
    *,
    relevant: bool,
    reason: str,
    now: datetime,
) -> Hit:
    case = editable_case(session, actor, case_id)
    hit = session.get(Hit, hit_id)
    if hit is None or hit.case_id != case.id:
        raise NotFoundError("no such hit in this case")
    reason = reason.strip()
    if len(reason) < MIN_REASON:
        raise InvalidInputError(f"a decision needs a reason of at least {MIN_REASON} characters")
    hit.status = "relevant" if relevant else "irrelevant"
    hit.decided_by = actor.id
    hit.decided_at = now
    hit.decision_note = reason
    audit.append(
        session,
        actor_id=actor.id,
        action="hit.decided",
        case_id=case.id,
        details={"hit_id": str(hit.id), "status": hit.status},
        now=now,
    )
    return hit


def alerts(session: Session, actor: Actor, limit: int = 100) -> list[tuple[Hit, str]]:
    """Undecided strong and possible hits in the cases this actor can see, newest first,
    with each case's reference."""
    query = (
        select(Hit, Case.reference)
        .join(Case, Case.id == Hit.case_id)
        .where(Hit.status == "pending", Hit.band.in_(ALERT_BANDS), Case.status != "approved")
        .order_by(Hit.published_at.desc().nulls_last(), Hit.id)
        .limit(limit)
    )
    if not actor.is_supervisor:
        query = query.where(Case.owner_id == actor.id)
    return [(hit, reference) for hit, reference in session.execute(query)]
