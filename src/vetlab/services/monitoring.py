"""Monitoring a case: news, forums and public channels read on a schedule for mentions of
the candidate and of the organisations confirmed as theirs.

A watch says which sources to read, how often and until when. Each run reads what is new
since the last one and keeps the items that mention the candidate (the full name in any
grammatical case, or the surname with an initial) or a confirmed organisation; each such
item is stored once per case as a hit for the analyst to judge. Nothing is read outside
the consent, and a watch stops by itself when consent is withdrawn, the case is approved
or its end date passes. Continuing after the vetting needs a legal basis of its own and a
new case.
"""

import logging
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from vetlab.blobs import BlobStore
from vetlab.core.mentions import assess_text, search_stem
from vetlab.core.model import Band, PersonName, PersonQuery
from vetlab.core.orgs import org_words
from vetlab.core.risk import Policy
from vetlab.core.translit import has_cyrillic
from vetlab.db.engine import SessionFactory
from vetlab.db.tables import Case, Consent, Hit, Match, MonitorRun, Subject, Watch
from vetlab.errors import (
    ConfigError,
    ConflictError,
    ForbiddenError,
    InvalidInputError,
    SourceError,
)
from vetlab.services import audit
from vetlab.services.cases import active_consent, editable_case, latest_screening, visible_case
from vetlab.services.evidence import EvidenceWriter
from vetlab.services.screening import latin_names, person_query
from vetlab.services.users import Actor
from vetlab.sources.feeds import FeedReader, newer_than
from vetlab.sources.gdelt import Gdelt
from vetlab.sources.telegram import TelegramPreview, check_channel

log = logging.getLogger(__name__)

GDELT, FEEDS, TELEGRAM = "gdelt", "feeds", "telegram"
MONITOR_SOURCES = (GDELT, FEEDS, TELEGRAM)
FIRST_LOOKBACK = timedelta(days=90)  # GDELT's DOC API keeps three months
OVERLAP = timedelta(hours=6)  # items indexed late still fall into the next window
MAX_WATCH_DAYS = 365
MAX_INTERVAL_HOURS = 720
ALERT_BANDS = (Band.STRONG.value, Band.POSSIBLE.value)
LOCK_NOT_AVAILABLE = "55P03"
_FEED_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{1,39}")


@dataclass(frozen=True)
class FeedConfig:
    name: str
    url: str


@dataclass(frozen=True)
class MonitoringConfig:
    """What the operator lets monitoring read: feeds and public channels are chosen here,
    never by the people using the API."""

    feeds: tuple[FeedConfig, ...] = ()
    telegram_channels: tuple[str, ...] = ()


def build_monitoring(document: Mapping[str, object]) -> MonitoringConfig:
    unknown = set(document) - {"version", "feeds", "telegram_channels"}
    if unknown:
        raise ConfigError(f"monitoring: unknown {sorted(unknown)}")
    if document.get("version") != 1:
        raise ConfigError("monitoring: version must be 1")
    feeds_raw = document.get("feeds") or []
    channels_raw = document.get("telegram_channels") or []
    if not isinstance(feeds_raw, list) or not isinstance(channels_raw, list):
        raise ConfigError("monitoring: feeds and telegram_channels must be lists")
    feeds = tuple(_feed(item, index) for index, item in enumerate(feeds_raw))
    if len({feed.name for feed in feeds}) != len(feeds):
        raise ConfigError("monitoring: feed names must be unique")
    try:
        channels = tuple(dict.fromkeys(check_channel(str(c)) for c in channels_raw))
    except InvalidInputError as error:
        raise ConfigError(f"monitoring.telegram_channels: {error}") from error
    return MonitoringConfig(feeds, channels)


def _feed(item: object, index: int) -> FeedConfig:
    if not isinstance(item, Mapping) or set(item) != {"name", "url"}:
        raise ConfigError(f"monitoring.feeds[{index}] needs exactly a name and a url")
    name, url = str(item["name"]), str(item["url"])
    if not _FEED_NAME.fullmatch(name):
        raise ConfigError(f"monitoring.feeds[{index}].name must be a short lower-case slug")
    if not url.startswith(("https://", "http://127.0.0.1", "http://localhost")):
        raise ConfigError(f"monitoring.feeds[{index}].url must be https://")
    return FeedConfig(name, url)


@dataclass(frozen=True)
class MonitorTools:
    blobs: BlobStore
    policy: Policy
    config: MonitoringConfig
    gdelt: Gdelt | None
    feeds: FeedReader | None
    telegram: TelegramPreview | None

    def unavailable(self, source: str) -> str | None:
        configured = {
            GDELT: self.gdelt is not None,
            FEEDS: self.feeds is not None and bool(self.config.feeds),
            TELEGRAM: self.telegram is not None and bool(self.config.telegram_channels),
        }
        return None if configured.get(source) else "not_configured"


@dataclass(frozen=True)
class WatchInput:
    sources: tuple[str, ...]
    interval_hours: int
    ends_on: date


def set_watch(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    data: WatchInput,
    tools: MonitorTools,
    now: datetime,
) -> Watch:
    case = editable_case(session, actor, case_id)
    sources = _checked_sources(data.sources, active_consent(session, case.id), tools)
    if not 1 <= data.interval_hours <= MAX_INTERVAL_HOURS:
        raise InvalidInputError(f"the interval must be 1 to {MAX_INTERVAL_HOURS} hours")
    latest_end = min(case.retention_until, now.date() + timedelta(days=MAX_WATCH_DAYS))
    if not now.date() <= data.ends_on <= latest_end:
        raise InvalidInputError(f"the end date must be between today and {latest_end}")
    watch = session.get(Watch, case.id)
    if watch is None:
        watch = Watch(case_id=case.id, created_by=actor.id, created_at=now, last_run_at=None)
        session.add(watch)
    watch.sources = sources
    watch.interval_hours = data.interval_hours
    watch.ends_on = data.ends_on
    watch.active = True
    watch.stopped_reason = None
    watch.next_run_at = now
    watch.updated_at = now
    session.flush()
    audit.append(
        session,
        actor_id=actor.id,
        action="watch.set",
        case_id=case.id,
        details={
            "sources": sources,
            "interval_hours": data.interval_hours,
            "ends_on": data.ends_on.isoformat(),
        },
        now=now,
    )
    return watch


def _checked_sources(requested: Sequence[str], consent: Consent, tools: MonitorTools) -> list[str]:
    chosen = list(dict.fromkeys(requested))
    if not chosen:
        raise InvalidInputError("choose at least one source")
    for source in chosen:
        if source not in MONITOR_SOURCES:
            raise InvalidInputError(f"{source!r} is not a monitoring source")
        if tools.policy.source(source).consent_scope not in consent.scopes:
            raise ForbiddenError(f"the consent does not cover {source}")
        if tools.unavailable(source):
            raise ConflictError(f"{source} is not configured on this server")
    return chosen


def stop_watch(session: Session, actor: Actor, case_id: uuid.UUID, now: datetime) -> Watch:
    case = editable_case(session, actor, case_id)
    watch = session.get(Watch, case.id)
    if watch is None or not watch.active:
        raise ConflictError("the case has no active watch")
    _stop(session, watch, "stopped_by_analyst", actor.id, now)
    return watch


def get_watch(session: Session, actor: Actor, case_id: uuid.UUID) -> Watch | None:
    return session.get(Watch, visible_case(session, actor, case_id).id)


def _stop(
    session: Session, watch: Watch, reason: str, actor_id: uuid.UUID | None, now: datetime
) -> None:
    watch.active = False
    watch.stopped_reason = reason
    watch.updated_at = now
    audit.append(
        session,
        actor_id=actor_id,
        action="watch.stopped",
        case_id=watch.case_id,
        details={"reason": reason},
        now=now,
    )


@dataclass(frozen=True)
class RunSummary:
    case_id: uuid.UUID
    reference: str
    run_id: uuid.UUID | None
    new_hits: int
    to_review: int
    sources: Mapping[str, Mapping[str, str | int]]
    stopped: str | None = None


def run_now(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    tools: MonitorTools,
    clock: Callable[[], datetime],
) -> RunSummary:
    case = editable_case(session, actor, case_id)
    try:
        watch = session.scalars(
            select(Watch).where(Watch.case_id == case.id).with_for_update(nowait=True)
        ).first()
    except OperationalError as error:
        if getattr(error.orig, "sqlstate", None) == LOCK_NOT_AVAILABLE:
            raise ConflictError("a monitoring run for this case is already in progress") from error
        raise
    if watch is None or not watch.active:
        raise ConflictError("the case has no active watch")
    return _run(session, case, watch, actor.id, tools, clock)


def run_due(
    sessions: SessionFactory, tools: MonitorTools, clock: Callable[[], datetime], limit: int = 50
) -> list[RunSummary]:
    """Run every watch whose time has come, each in its own transaction. Several workers
    can run this at once: a watch being run is locked and skipped by the others."""
    summaries = []
    for _ in range(limit):
        with sessions.begin() as session:
            watch = session.scalars(
                select(Watch)
                .where(Watch.active, Watch.next_run_at <= clock())
                .order_by(Watch.next_run_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).first()
            if watch is None:
                break
            case_id = watch.case_id
            try:
                with session.begin_nested():
                    summaries.append(
                        _run(session, session.get_one(Case, case_id), watch, None, tools, clock)
                    )
            except Exception:  # a worker loop: one broken case must not stop the others
                log.exception("monitoring run failed", extra={"case_id": str(case_id)})
                watch.next_run_at = clock() + timedelta(hours=watch.interval_hours)
                summaries.append(RunSummary(case_id, "", None, 0, 0, {}, "error"))
    return summaries


def _run(
    session: Session,
    case: Case,
    watch: Watch,
    run_by: uuid.UUID | None,
    tools: MonitorTools,
    clock: Callable[[], datetime],
) -> RunSummary:
    started = clock()
    stop = _stop_reason(session, case, watch, started.date())
    if stop is not None:
        _stop(session, watch, stop, run_by, started)
        return RunSummary(case.id, case.reference, None, 0, 0, {}, stop)
    period_from = watch.last_run_at - OVERLAP if watch.last_run_at else started - FIRST_LOOKBACK
    run = MonitorRun(
        id=uuid.uuid4(),
        case_id=case.id,
        run_by=run_by,
        started_at=started,
        finished_at=started,
        period_from=period_from,
        period_to=started,
        sources={},
    )
    session.add(run)
    session.flush()
    reader = _Reader(
        session,
        tools,
        run,
        watch_terms(session, case),
        since=period_from if watch.last_run_at else None,
        known=_known_items(session, case.id),
    )
    consent = session.get_one(Consent, case.id)
    outcomes = {source: reader.attempt(source, consent) for source in watch.sources}
    run.sources = outcomes
    run.finished_at = clock()
    watch.last_run_at = started
    watch.next_run_at = started + timedelta(hours=watch.interval_hours)
    watch.updated_at = run.finished_at
    to_review = sum(1 for hit in reader.hits if hit.band in ALERT_BANDS)
    audit.append(
        session,
        actor_id=run_by,
        action="monitoring.run",
        case_id=case.id,
        details={
            "run_id": str(run.id),
            "sources": [f"{key}:{value['status']}" for key, value in sorted(outcomes.items())],
            "new_hits": len(reader.hits),
        },
        now=run.finished_at,
    )
    return RunSummary(case.id, case.reference, run.id, len(reader.hits), to_review, outcomes)


def _stop_reason(session: Session, case: Case, watch: Watch, today: date) -> str | None:
    consent = session.get(Consent, case.id)
    if case.status == "approved":
        return "case_approved"
    if consent is None or consent.withdrawn_at is not None:
        return "consent_withdrawn"
    if today > watch.ends_on:
        return "ended"
    return None


def _known_items(session: Session, case_id: uuid.UUID) -> set[tuple[str, str]]:
    rows = session.execute(select(Hit.source, Hit.item_ref).where(Hit.case_id == case_id))
    return {(source, ref) for source, ref in rows}


@dataclass(frozen=True)
class Terms:
    """What a run looks for: the candidate's names, and their confirmed organisations."""

    query: PersonQuery
    person_phrases: tuple[str, ...]  # "Given Surname" in Latin, for GDELT
    surnames: tuple[str, ...]  # stems, for the channels' own prefix search
    org_names: tuple[str, ...]  # as the registers write them
    org_phrases: tuple[str, ...]  # Latin names of two or more words, for GDELT


def watch_terms(session: Session, case: Case) -> Terms:
    subject = session.get_one(Subject, case.id)
    base = person_query(subject)
    latin = latin_names(subject)
    names = list(base.names) + [PersonName(surname, given) for given, surname in latin]
    query = PersonQuery(tuple(dict.fromkeys(names)), base.birth_date, base.citizenships)
    org_names = confirmed_organisations(session, case.id)
    org_phrases = []
    for name in org_names:
        words = org_words(name)
        phrase = " ".join(words)
        if len(words) >= 2 and all(len(w) >= 3 for w in words) and not has_cyrillic(phrase):
            org_phrases.append(phrase)
    return Terms(
        query,
        tuple(dict.fromkeys(f"{given} {surname}" for given, surname in latin)),
        tuple(dict.fromkeys(search_stem(name) for name in (subject.surname, latin[0][1]))),
        org_names,
        tuple(dict.fromkeys(org_phrases)),
    )


def confirmed_organisations(session: Session, case_id: uuid.UUID) -> tuple[str, ...]:
    """Companies the latest screening confirmed the candidate owns, runs or ran."""
    screening = latest_screening(session, case_id)
    if screening is None:
        return ()
    names: list[str] = []
    for match in session.scalars(
        select(Match).where(
            Match.screening_id == screening.id,
            Match.status == "confirmed",
            Match.parent_id.is_(None),
            Match.target == "person",
        )
    ):
        company = match.record.get("company")
        if match.source == "ua_edr" and isinstance(company, dict) and company.get("name"):
            names.append(str(company["name"]))
        names.extend(
            str(appointment["company"])
            for appointment in match.record.get("appointments") or []
            if isinstance(appointment, dict) and appointment.get("company")
        )
    return tuple(dict.fromkeys(names))


@dataclass(frozen=True)
class _Item:
    source: str
    item_ref: str
    url: str | None
    title: str
    published_at: datetime | None
    text: str
    evidence_id: uuid.UUID
    found_by: tuple[str, str] | None = None


@dataclass
class _Reader:
    session: Session
    tools: MonitorTools
    run: MonitorRun
    terms: Terms
    since: datetime | None
    known: set[tuple[str, str]]
    hits: list[Hit] = field(default_factory=list)

    def attempt(self, source: str, consent: Consent) -> dict[str, str | int]:
        if self.tools.policy.source(source).consent_scope not in consent.scopes:
            return {"status": "skipped", "reason": "outside_consent"}
        reason = self.tools.unavailable(source)
        if reason:
            return {"status": "skipped", "reason": reason}
        hits_before, known_before = len(self.hits), set(self.known)
        writer = EvidenceWriter(self.session, self.tools.blobs, self.run.case_id)
        readers = {GDELT: self._gdelt, FEEDS: self._feeds, TELEGRAM: self._telegram}
        try:
            with self.session.begin_nested():
                read = readers[source](writer)
        except SourceError as error:
            del self.hits[hits_before:]
            self.known = known_before
            return {"status": "failed", "reason": "source_error", "detail": str(error)}
        return {"status": "ok", "items": read, "hits": len(self.hits) - hits_before}

    def _gdelt(self, writer: EvidenceWriter) -> int:
        gdelt = self.tools.gdelt
        if gdelt is None:
            raise SourceError(GDELT, "not configured")
        searches = [(phrase, "person") for phrase in self.terms.person_phrases] + [
            (phrase, "organisation") for phrase in self.terms.org_phrases
        ]
        read = 0
        for phrase, target in searches:
            articles, fetched = gdelt.search(phrase, self.run.period_from, self.run.period_to)
            evidence = writer.response(GDELT, fetched, "News article list")
            for article in articles:
                read += 1
                self._consider(
                    _Item(
                        GDELT,
                        article.url,
                        article.url,
                        article.title,
                        article.seen_at,
                        article.title,
                        evidence,
                        (phrase, target),
                    )
                )
        return read

    def _feeds(self, writer: EvidenceWriter) -> int:
        reader = self.tools.feeds
        if reader is None:
            raise SourceError(FEEDS, "not configured")
        read = 0
        for feed in self.tools.config.feeds:
            items, fetched = reader.read(feed.name, feed.url)
            evidence = writer.response(FEEDS, fetched, "Feed")
            for item in newer_than(items, self.since):
                read += 1
                self._consider(
                    _Item(
                        FEEDS,
                        f"{feed.name}:{item.item_id}",
                        item.link,
                        item.title,
                        item.published,
                        f"{item.title}\n{item.text}",
                        evidence,
                    )
                )
        return read

    def _telegram(self, writer: EvidenceWriter) -> int:
        preview = self.tools.telegram
        if preview is None:
            raise SourceError(TELEGRAM, "not configured")
        read = 0
        for channel in self.tools.config.telegram_channels:
            for surname in self.terms.surnames:
                posts, fetched = preview.search(channel, surname)
                evidence = writer.response(TELEGRAM, fetched, "Channel search")
                for post in posts:
                    read += 1
                    title = f"@{post.channel}: {' '.join(post.text.split()[:12])}"
                    self._consider(
                        _Item(
                            TELEGRAM,
                            post.post_id,
                            post.url,
                            title,
                            post.published,
                            post.text,
                            evidence,
                        )
                    )
        return read

    def _consider(self, item: _Item) -> None:
        key = (item.source, item.item_ref)
        if key in self.known:
            return
        found = assess_text(item.text, self.terms.query, self.terms.org_names, item.found_by)
        if found is None:
            return
        self.known.add(key)
        assessment = found.mention.assessment
        hit = Hit(
            id=uuid.uuid4(),
            case_id=self.run.case_id,
            run_id=self.run.id,
            source=item.source,
            item_ref=item.item_ref,
            url=item.url,
            title=item.title[:500] or "-",
            published_at=item.published_at,
            snippet=found.mention.snippet[:1000],
            target=found.target,
            matched=assessment.matched_name[:300],
            score=Decimal(str(assessment.score)),
            band=assessment.band.value,
            reasons=[
                {"code": reason.code.value, "values": dict(reason.values)}
                for reason in assessment.reasons
            ],
            evidence_id=item.evidence_id,
            status="pending",
        )
        self.session.add(hit)
        self.session.flush()
        self.hits.append(hit)
