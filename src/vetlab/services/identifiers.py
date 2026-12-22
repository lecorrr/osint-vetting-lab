"""Usernames and websites in a case: the ones the candidate declared at intake, and the ones
the analyst found while working the case.

A found one needs a note saying where it was found, because it widens what the next
screening looks up and what the search plan writes. The audit log records that one was
added and by whom; the value itself stays with the case and goes when the case goes.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from vetlab.core.accounts import normalize_username
from vetlab.core.websites import normalize_domain
from vetlab.db.tables import Identifier
from vetlab.errors import ConflictError, InvalidInputError
from vetlab.services import audit
from vetlab.services.cases import editable_case, visible_case
from vetlab.services.users import Actor

MAX_IDENTIFIERS = 40
MIN_NOTE, MAX_NOTE = 3, 2000


class IdentifierKind(StrEnum):
    USERNAME = "username"
    DOMAIN = "domain"


@dataclass(frozen=True)
class NewIdentifier:
    kind: IdentifierKind
    value: str
    note: str


def normalized(kind: IdentifierKind, value: str) -> str:
    match kind:
        case IdentifierKind.USERNAME:
            return normalize_username(value)
        case IdentifierKind.DOMAIN:
            return normalize_domain(value)


def add_identifier(
    session: Session, actor: Actor, case_id: uuid.UUID, new: NewIdentifier, now: datetime
) -> Identifier:
    case = editable_case(session, actor, case_id)
    value = normalized(new.kind, new.value)
    note = new.note.strip()
    if not MIN_NOTE <= len(note) <= MAX_NOTE:
        raise InvalidInputError(
            f"say where it was found: a note of {MIN_NOTE} to {MAX_NOTE} characters"
        )
    existing = session.scalar(
        select(Identifier.id).where(
            Identifier.case_id == case.id,
            Identifier.kind == new.kind.value,
            func.lower(Identifier.value) == value.lower(),
        )
    )
    if existing is not None:
        raise ConflictError(f"the case already has this {new.kind.value}")
    count = session.scalar(
        select(func.count())
        .select_from(Identifier)
        .where(Identifier.case_id == case.id, Identifier.origin == "found")
    )
    if (count or 0) >= MAX_IDENTIFIERS:
        raise InvalidInputError(
            f"a case holds at most {MAX_IDENTIFIERS} usernames and websites the analyst found"
        )
    identifier = Identifier(
        id=uuid.uuid4(),
        case_id=case.id,
        kind=new.kind.value,
        value=value,
        origin="found",
        note=note,
        added_by=actor.id,
        added_at=now,
    )
    session.add(identifier)
    session.flush()
    audit.append(
        session,
        actor_id=actor.id,
        action="identifier.added",
        case_id=case.id,
        details={"identifier_id": str(identifier.id), "kind": new.kind.value},
        now=now,
    )
    return identifier


def list_identifiers(session: Session, actor: Actor, case_id: uuid.UUID) -> list[Identifier]:
    case = visible_case(session, actor, case_id)
    return list(
        session.scalars(
            select(Identifier)
            .where(Identifier.case_id == case.id)
            .order_by(Identifier.kind, Identifier.origin, Identifier.value)
        )
    )
