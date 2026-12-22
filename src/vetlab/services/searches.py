"""Searches the analyst runs by hand: the plan of queries written for each engine, the
profile addresses to open on platforms the program does not query itself, and the log of
what was run and what came of it.

The plan is built from the case as it stands, so a query's key changes when the data it
was written from changes; an entry in the log keeps the query as it was run. Both need a
consent that covers web searches.
"""

import hashlib
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from vetlab.core.accounts import PLATFORMS, Platform
from vetlab.core.risk import Policy
from vetlab.core.search import ENGINES, SearchPlan, SearchSubject, plan
from vetlab.db.tables import Claim, Identifier, SearchLogEntry, Subject
from vetlab.errors import ForbiddenError, InvalidInputError
from vetlab.services import audit
from vetlab.services.cases import active_consent, editable_case, visible_case
from vetlab.services.screening import latin_names
from vetlab.services.users import Actor

WEB_SEARCH = "web_search"  # the consent scope
MAX_QUERY = 2048
MIN_NOTE, MAX_NOTE = 3, 2000


class LogKind(StrEnum):
    SEARCH = "search"  # a query on a search engine
    PROFILE = "profile"  # a profile address opened on a platform


class LogOutcome(StrEnum):
    NOTHING_RELEVANT = "nothing_relevant"
    RELEVANT = "relevant"


@dataclass(frozen=True)
class ProfileLink:
    key: str
    platform: Platform
    username: str
    url: str


@dataclass(frozen=True)
class CasePlan:
    searches: SearchPlan
    profiles: tuple[ProfileLink, ...]
    logged: frozenset[str]  # keys of planned items the log refers to

    def profile(self, key: str) -> ProfileLink | None:
        return next((link for link in self.profiles if link.key == key), None)

    @property
    def query_keys(self) -> frozenset[str]:
        return frozenset(query.key for _, queries in self.searches.groups for query in queries)

    @property
    def unlogged_queries(self) -> int:
        return len(self.query_keys - self.logged)

    @property
    def unlogged_profiles(self) -> int:
        return len({link.key for link in self.profiles} - self.logged)


@dataclass(frozen=True)
class NewLogEntry:
    kind: LogKind
    target: str  # a search engine or a platform
    outcome: LogOutcome
    query: str | None = None  # as run; defaults to the planned one
    plan_key: str | None = None
    note: str | None = None  # required when something relevant came of it


def search_subject(
    subject: Subject, claims: Sequence[Claim], identifiers: Sequence[Identifier]
) -> SearchSubject:
    """The names in the forms people write them: given name first as the press does, and
    surname first with the patronymic as Ukrainian registers and court decisions do."""
    given, surname = subject.given_name, subject.surname
    official = " ".join(filter(None, (surname, given, subject.patronymic)))
    latin = latin_names(subject)
    return SearchSubject(
        native_names=_unique((f"{given} {surname}", official)),
        latin_names=_unique(f"{first} {last}" for first, last in latin),
        surnames=_unique((surname, *(last for _, last in latin))),
        organisations=_unique(claim.organisation for claim in claims),
        websites=_unique(item.value for item in identifiers if item.kind == "domain"),
        usernames=_unique(item.value for item in identifiers if item.kind == "username"),
    )


def profile_links(identifiers: Sequence[Identifier]) -> tuple[ProfileLink, ...]:
    """Each username on each platform the program does not query itself, where the
    platform's rules allow the name."""
    return tuple(
        ProfileLink(
            _key("profile", platform.id, item.value),
            platform,
            item.value,
            platform.profile_url(item.value),
        )
        for item in identifiers
        if item.kind == "username"
        for platform in PLATFORMS.values()
        if not platform.checked and platform.allows(item.value)
    )


def case_plan(session: Session, actor: Actor, case_id: uuid.UUID, policy: Policy) -> CasePlan:
    case = visible_case(session, actor, case_id)
    _require_consent(session, case.id)
    return plan_for(session, case.id, policy)


def plan_for(session: Session, case_id: uuid.UUID, policy: Policy) -> CasePlan:
    """The plan without access checks, for callers that made them (the report)."""
    subject = session.get_one(Subject, case_id)
    claims = list(
        session.scalars(select(Claim).where(Claim.case_id == case_id).order_by(Claim.start_date))
    )
    identifiers = list(
        session.scalars(
            select(Identifier)
            .where(Identifier.case_id == case_id)
            .order_by(Identifier.kind, Identifier.added_at, Identifier.value)
        )
    )
    keys = session.scalars(
        select(SearchLogEntry.plan_key).where(
            SearchLogEntry.case_id == case_id, SearchLogEntry.plan_key.is_not(None)
        )
    )
    return CasePlan(
        plan(search_subject(subject, claims, identifiers), policy.searches),
        profile_links(identifiers),
        frozenset(key for key in keys if key),
    )


def log_search(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    entry: NewLogEntry,
    policy: Policy,
    now: datetime,
) -> SearchLogEntry:
    case = editable_case(session, actor, case_id)
    _require_consent(session, case.id)
    query = _query(entry, plan_for(session, case.id, policy))
    note = (entry.note or "").strip() or None
    if entry.outcome is LogOutcome.RELEVANT and note is None:
        raise InvalidInputError("say what was relevant in a note")
    if note is not None and not MIN_NOTE <= len(note) <= MAX_NOTE:
        raise InvalidInputError(f"a note has {MIN_NOTE} to {MAX_NOTE} characters")
    row = SearchLogEntry(
        id=uuid.uuid4(),
        case_id=case.id,
        kind=entry.kind.value,
        target=entry.target,
        query=query,
        plan_key=entry.plan_key,
        outcome=entry.outcome.value,
        note=note,
        run_by=actor.id,
        run_at=now,
    )
    session.add(row)
    session.flush()
    audit.append(
        session,
        actor_id=actor.id,
        action="search.logged",
        case_id=case.id,
        details={
            "entry_id": str(row.id),
            "kind": entry.kind.value,
            "target": entry.target,
            "outcome": entry.outcome.value,
            "planned": entry.plan_key is not None,
        },
        now=now,
    )
    return row


def search_log(session: Session, actor: Actor, case_id: uuid.UUID) -> list[SearchLogEntry]:
    case = visible_case(session, actor, case_id)
    return log_for(session, case.id)


def log_for(session: Session, case_id: uuid.UUID) -> list[SearchLogEntry]:
    return list(
        session.scalars(
            select(SearchLogEntry)
            .where(SearchLogEntry.case_id == case_id)
            .order_by(SearchLogEntry.run_at, SearchLogEntry.id)
        )
    )


def _query(entry: NewLogEntry, case: CasePlan) -> str:
    """The query as run: the one given, or the planned one in the target's syntax."""
    targets = ENGINES if entry.kind is LogKind.SEARCH else PLATFORMS
    if entry.target not in targets:
        noun = "search engine" if entry.kind is LogKind.SEARCH else "platform"
        raise InvalidInputError(f"the {noun} must be one of {', '.join(sorted(targets))}")
    planned = _planned(entry, case) if entry.plan_key else None
    query = (entry.query or "").strip() or planned
    if not query:
        raise InvalidInputError("give the query that was run, or the key of a planned one")
    if len(query) > MAX_QUERY:
        raise InvalidInputError(f"a query has at most {MAX_QUERY} characters")
    return query


def _planned(entry: NewLogEntry, case: CasePlan) -> str:
    key = entry.plan_key or ""
    if entry.kind is LogKind.SEARCH:
        engine = ENGINES[entry.target]
        query = case.searches.find(key)
        if query is None:
            raise InvalidInputError("no such query in the case's search plan")
        rendered = next(item for item in query.renderings if item.engine == engine.id)
        if rendered.query is None:
            raise InvalidInputError(
                f"the plan does not offer this query on {engine.label} ({rendered.declined})"
            )
        return rendered.query
    link = case.profile(key)
    if link is None or link.platform.id != entry.target:
        raise InvalidInputError("no such profile address in the case's search plan")
    return link.url


def _require_consent(session: Session, case_id: uuid.UUID) -> None:
    if WEB_SEARCH not in active_consent(session, case_id).scopes:
        raise ForbiddenError("the consent does not cover web searches")


def _key(*parts: str) -> str:
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


def _unique(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(" ".join(value.split()) for value in values if value.strip()))
