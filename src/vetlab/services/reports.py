"""Assembling a case's report: what the latest screening found, what monitoring found,
what the analyst decided, the findings and their risk, the pages saved, the images, and
every piece of evidence they rest on, numbered."""

import base64
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from vetlab.blobs import BlobStore
from vetlab.core.accounts import PLATFORMS
from vetlab.core.graph import CANDIDATE, Graph, Step, radial_layout
from vetlab.core.images import (
    WARNINGS,
    Depicts,
    Provenance,
    SignalCode,
    exif_time,
    reverse_search_links,
    reverse_search_withheld,
)
from vetlab.core.risk import Label, Level, Policy, RatedFinding, summarize
from vetlab.core.search import ENGINES
from vetlab.db.tables import (
    Capture,
    Check,
    Claim,
    Consent,
    Evidence,
    Finding,
    Hit,
    Identifier,
    Image,
    Match,
    MonitorRun,
    Screening,
    Subject,
    User,
    Watch,
)
from vetlab.reporting import model
from vetlab.reporting.images import preview_png
from vetlab.reporting.render import render_html, render_pdf
from vetlab.services import audit
from vetlab.services.cases import latest_screening, visible_case
from vetlab.services.graph import case_graph
from vetlab.services.presence import ACCOUNT_SOURCES, RDAP, website_views
from vetlab.services.review import finding_evidence
from vetlab.services.screening import SCREENING_SOURCES
from vetlab.services.searches import WEB_SEARCH, log_for, plan_for
from vetlab.services.users import Actor


@dataclass(frozen=True)
class RenderedReport:
    reference: str
    approved: bool
    media_type: str
    body: bytes


def render_report(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    policy: Policy,
    *,
    language: str,
    fmt: str,
    now: datetime,
    blobs: BlobStore,
) -> RenderedReport:
    data = build_report(session, actor, case_id, policy, now, blobs)
    html = render_html(data, language)
    audit.append(
        session,
        actor_id=actor.id,
        action="report.generated",
        case_id=case_id,
        details={"language": language, "format": fmt, "approved": data.approved},
        now=now,
    )
    if fmt == "pdf":
        return RenderedReport(data.reference, data.approved, "application/pdf", render_pdf(html))
    return RenderedReport(data.reference, data.approved, "text/html; charset=utf-8", html.encode())


class _Numbering:
    """Evidence references E1, E2, ... in the order the report first cites them."""

    def __init__(self) -> None:
        self.refs: dict[uuid.UUID, str] = {}

    def ref(self, evidence_id: uuid.UUID | None) -> str | None:
        if evidence_id is None:
            return None
        return self.refs.setdefault(evidence_id, f"E{len(self.refs) + 1}")


def build_report(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    policy: Policy,
    now: datetime,
    blobs: BlobStore,
) -> model.ReportData:
    case = visible_case(session, actor, case_id)
    subject = session.get_one(Subject, case.id)
    consent = session.get(Consent, case.id)
    screening = latest_screening(session, case.id)
    users = {user.id: user.username for user in session.scalars(select(User))}
    numbering = _Numbering()
    rank = {level.id: index for index, level in enumerate(policy.levels)}
    findings = sorted(
        session.scalars(
            select(Finding)
            .where(Finding.case_id == case.id)
            .order_by(Finding.created_at, Finding.id)
        ),
        key=lambda f: (-rank[policy.level(f.likelihood, f.impact).id], -f.likelihood * f.impact),
    )
    finding_items = [
        _finding(policy, number, finding, numbering, finding_evidence(session, finding.id))
        for number, finding in enumerate(findings, start=1)
    ]
    summary = summarize(
        policy, [RatedFinding(f.category, f.likelihood, f.impact) for f in findings]
    )
    matches: list[Match] = []
    checks: list[Check] = []
    if screening is not None:
        matches = list(
            session.scalars(
                select(Match)
                .where(Match.screening_id == screening.id)
                .order_by(Match.parent_id.nulls_first(), Match.score.desc())
            )
        )
        checks = list(session.scalars(select(Check).where(Check.screening_id == screening.id)))
    claims = list(
        session.scalars(select(Claim).where(Claim.case_id == case.id).order_by(Claim.start_date))
    )
    claim_items = [
        _claim(claim, [c for c in checks if c.claim_id == claim.id], numbering) for claim in claims
    ]
    other_checks = [_check(check, numbering) for check in checks if check.claim_id is None]
    match_items = [_match(policy, match, users, numbering) for match in matches]
    captures = list(
        session.scalars(
            select(Capture).where(Capture.case_id == case.id).order_by(Capture.captured_at)
        )
    )
    monitoring = _monitoring(session, policy, case.id, users, numbering, captures)
    shots = {
        evidence_id: sha256
        for evidence_id, sha256 in session.execute(
            select(Evidence.id, Evidence.sha256).where(
                Evidence.id.in_([c.screenshot_id for c in captures])
            )
        )
    }
    capture_items = [
        _capture(c, users, numbering, _preview(blobs, shots.get(c.screenshot_id))) for c in captures
    ]
    image_items = _images(session, case.id, users, numbering, blobs)
    identifiers = list(
        session.scalars(
            select(Identifier)
            .where(Identifier.case_id == case.id)
            .order_by(Identifier.kind, Identifier.origin, Identifier.added_at, Identifier.value)
        )
    )
    websites = _websites(session, case.id, screening, numbering)
    accounts = _accounts(policy, identifiers, screening, numbering)
    covered = consent is not None and WEB_SEARCH in consent.scopes
    searches = _searches(session, policy, case.id, users, covered=covered)
    connections = _connections(case_graph(session, actor, case.id, policy, blobs).graph, numbering)
    consent_document = numbering.ref(consent.document_id) if consent else None
    evidence = _evidence(session, numbering)
    return model.ReportData(
        reference=case.reference,
        generated_at=now,
        approved=case.status == "approved",
        position=case.position,
        purpose=case.purpose,
        legal_basis=case.legal_basis,
        analyst=users.get(case.owner_id, "?"),
        approver=users.get(case.approved_by) if case.approved_by else None,
        approved_at=case.approved_at,
        retention_until=case.retention_until,
        subject_name=" ".join(
            p for p in (subject.surname, subject.given_name, subject.patronymic) if p
        ),
        subject_latin=" ".join(p for p in (subject.given_name_latin, subject.surname_latin) if p)
        or None,
        birth_date=subject.birth_date,
        citizenships=list(subject.citizenships),
        declared_no_interests=subject.declared_no_interests,
        emails=list(subject.emails),
        profiles=list(subject.profiles),
        consent_given_on=consent.given_on if consent else None,
        consent_scopes=[
            policy.consent_scopes[s]
            for s in (consent.scopes if consent else [])
            if s in policy.consent_scopes
        ],
        consent_document=consent_document,
        screened_at=screening.finished_at if screening else None,
        sources=_sources(policy, screening.sources if screening else {}),
        overall=_level(summary.overall) if summary.overall else None,
        levels=[_level(level) for level in policy.levels],
        matrix=[
            [
                (summary.cells.get((likelihood, impact), 0), policy.level(likelihood, impact).id)
                for impact in range(1, 6)
            ]
            for likelihood in range(5, 0, -1)
        ],
        findings=finding_items,
        claims=claim_items,
        other_checks=other_checks,
        matches=match_items,
        evidence=evidence,
        monitoring=monitoring,
        captures=capture_items,
        images=image_items,
        connections=connections,
        usernames=[i.value for i in identifiers if i.kind == "username" and i.origin == "declared"],
        websites=websites,
        accounts=accounts,
        searches=searches,
    )


def _websites(
    session: Session, case_id: uuid.UUID, screening: Screening | None, numbering: _Numbering
) -> list[model.WebsiteItem]:
    if screening is None:
        return []
    registry_ran = screening.sources.get(RDAP, {}).get("status") == "ok"
    items = []
    for view in website_views(session, case_id, screening.id):
        record = view.record
        registration, certificates, archive = (
            record.registration,
            record.certificates,
            record.archive,
        )
        if registration is None:
            registry = "no_service" if registry_ran else "not_consulted"
        else:
            registry = "found" if registration.get("found") else "not_registered"
        items.append(
            model.WebsiteItem(
                domain=view.domain,
                origin=view.origin,
                note=view.note,
                organisations=list(view.organisations),
                registry=registry,
                registered_on=_value(registration, "registered_on"),
                registrar=_value(registration, "registrar"),
                certificates=int(certificates["count"]) if certificates else None,
                certificates_first=_value(certificates, "first_issued_on"),
                certificates_last=_value(certificates, "last_issued_on"),
                issuers=[str(i) for i in (certificates or {}).get("issuers", [])],
                archive_months=int(archive["months"]) if archive else None,
                archive_first=_value(archive, "first_on"),
                archive_last=_value(archive, "last_on"),
                links=[(link.kind, link.url) for link in view.archive_links],
                evidence=[
                    ref
                    for evidence_id in (
                        record.registration_evidence_id,
                        record.certificates_evidence_id,
                        record.archive_evidence_id,
                    )
                    if (ref := numbering.ref(evidence_id))
                ],
            )
        )
    return items


def _value(record: Mapping[str, Any] | None, key: str) -> str | None:
    value = (record or {}).get(key)
    return str(value) if value not in (None, "") else None


def _accounts(
    policy: Policy,
    identifiers: Sequence[Identifier],
    screening: Screening | None,
    numbering: _Numbering,
) -> list[model.UsernameLine]:
    """Each username on each platform: found, not found, a name the platform does not
    allow, or not checked (outside the consent, or the platform failed)."""
    outcomes = screening.sources if screening else {}
    lines = []
    for identifier in (i for i in identifiers if i.kind == "username"):
        results: list[tuple[Label, str, str | None]] = []
        for source in ACCOUNT_SOURCES:
            lookups = outcomes.get(source, {}).get("lookups", [])
            found = next((x for x in lookups if x.get("username") == identifier.value), None)
            evidence = found.get("evidence_id") if found else None
            results.append(
                (
                    policy.source(source).label,
                    str(found["result"]) if found else "not_checked",
                    numbering.ref(uuid.UUID(evidence)) if evidence else None,
                )
            )
        lines.append(model.UsernameLine(identifier.value, identifier.origin, results))
    return lines


def _searches(
    session: Session,
    policy: Policy,
    case_id: uuid.UUID,
    users: Mapping[uuid.UUID, str],
    *,
    covered: bool,
) -> model.Searches | None:
    """The searches logged, and how much of the plan was not: a report says what was not
    looked at as well as what was."""
    entries = log_for(session, case_id)
    if not entries and not covered:
        return None
    plan = plan_for(session, case_id, policy)
    return model.Searches(
        entries=[
            model.SearchItem(
                run_at=entry.run_at,
                run_by=users.get(entry.run_by, "?"),
                kind=entry.kind,
                target=_target_label(entry.kind, entry.target),
                query=entry.query,
                planned=entry.plan_key is not None,
                outcome=entry.outcome,
                note=entry.note,
            )
            for entry in entries
        ],
        planned_queries=len(plan.query_keys),
        unlogged_queries=plan.unlogged_queries,
        planned_profiles=len(plan.profiles),
        unlogged_profiles=plan.unlogged_profiles,
    )


def _target_label(kind: str, target: str) -> str:
    if kind == "search":
        engine = ENGINES.get(target)
        return engine.label if engine else target
    platform = PLATFORMS.get(target)
    return platform.label if platform else target


def _connections(graph: Graph, numbering: _Numbering) -> model.Connections:
    places = radial_layout(graph)
    nodes = [
        model.DiagramNode(
            key=node.key,
            kind=node.kind.value,
            label=node.label,
            candidate=node.key == CANDIDATE,
            risks=[flag.value for flag in node.risks],
            x=places[node.key][0],
            y=places[node.key][1],
        )
        for node in sorted(graph.nodes.values(), key=lambda node: node.key)
    ]
    edges = []
    for edge in graph.edges:
        shares = [link.share_percent for link in edge.links if link.share_percent is not None]
        edges.append(
            model.DiagramEdge(
                source=edge.source,
                target=edge.target,
                firm=edge.firm,
                relations=list(dict.fromkeys(link.relation.value for link in edge.links)),
                share_percent=max(shares) if shares else None,
            )
        )
    paths = [
        model.RiskPath(
            steps=[
                model.PathStep(
                    relations=list(dict.fromkeys(link.relation.value for link in step.edge.links)),
                    forward=step.forward,
                    firm=step.edge.firm,
                    evidence=_refs(_step_evidence(graph, step), numbering),
                    label=graph.nodes[step.end].label,
                    risks=[flag.value for flag in graph.nodes[step.end].risks],
                )
                for step in path.steps
            ],
            firm=path.firm,
        )
        for path in graph.risk_paths()
    ]
    return model.Connections(graph.nodes[CANDIDATE].label, nodes, edges, paths)


def _step_evidence(graph: Graph, step: Step) -> list[str]:
    """What a step rests on: its links, and the listing or court record behind any risk
    of the node it reaches."""
    items = [item for link in step.edge.links for item in link.evidence]
    return list(dict.fromkeys([*items, *graph.nodes[step.end].evidence]))


def _refs(items: Sequence[str], numbering: _Numbering) -> list[str]:
    return [ref for item in items if (ref := numbering.ref(uuid.UUID(item)))]


def _level(level: Level) -> model.LevelInfo:
    return model.LevelInfo(level.id, level.label, level.handling)


def _finding(
    policy: Policy,
    number: int,
    finding: Finding,
    numbering: _Numbering,
    evidence_ids: list[uuid.UUID],
) -> model.FindingItem:
    level = policy.level(finding.likelihood, finding.impact)
    return model.FindingItem(
        number=number,
        category=policy.category(finding.category).label,
        title=Label(finding.title_uk, finding.title_en),
        statement=Label(finding.statement_uk, finding.statement_en),
        reliability=finding.reliability,
        credibility=finding.credibility,
        likelihood=finding.likelihood,
        impact=finding.impact,
        level_id=level.id,
        level=level.label,
        evidence=[ref for evidence_id in evidence_ids if (ref := numbering.ref(evidence_id))],
    )


def _claim(claim: Claim, checks: list[Check], numbering: _Numbering) -> model.ClaimItem:
    return model.ClaimItem(
        organisation=claim.organisation,
        country=claim.country,
        registration_number=claim.registration_number,
        role=claim.role,
        position_title=claim.position_title,
        start=claim.start_date,
        end=claim.end_date,
        checks=[_check(check, numbering) for check in checks],
        website=claim.website,
    )


def _check(check: Check, numbering: _Numbering) -> model.CheckItem:
    return model.CheckItem(
        check.outcome,
        check.code,
        check.severity,
        {key: str(value) for key, value in check.details.items()},
        numbering.ref(check.evidence_id),
    )


def _match(
    policy: Policy, match: Match, users: Mapping[uuid.UUID, str], numbering: _Numbering
) -> model.MatchItem:
    source = (
        policy.sources[match.source].label
        if match.source in policy.sources
        else Label(match.source, match.source)
    )
    return model.MatchItem(
        source=source,
        target=match.target,
        band=match.band,
        score=f"{match.score:.2f}",
        title=_match_title(match.record),
        facts=_facts(match.record),
        reasons=[
            model.Reason(
                str(reason["code"]), {k: str(v) for k, v in dict(reason.get("values", {})).items()}
            )
            for reason in match.reasons
        ],
        link=[_step(step) for step in match.link],
        status=match.status,
        decided_by=users.get(match.decided_by) if match.decided_by else None,
        decided_at=match.decided_at,
        note=match.decision_note,
        evidence=numbering.ref(match.evidence_id) or "",
    )


def _match_title(record: Mapping[str, Any]) -> str:
    if record.get("profile_url"):  # an account on a platform
        name = record.get("display_name")
        return f"{record.get('username')} ({name})" if name else str(record.get("username"))
    return str(record.get("name") or record.get("case_name") or record.get("email") or "?")


def _facts(record: Mapping[str, Any]) -> list[tuple[str, str]]:
    facts: list[tuple[str, str]] = []

    def add(code: str, value: object) -> None:
        if isinstance(value, list):
            value = "; ".join(str(item) for item in value)
        if value not in (None, "", []):
            facts.append((code, str(value)))

    company = record.get("company")
    if isinstance(company, Mapping):
        add("company", f"{company.get('name')} ({company.get('edrpou')})")
        add("register_status", company.get("status"))
    add("role", record.get("role"))
    if record.get("share_percent"):
        add("share", f"{record['share_percent']} %")
    elif record.get("share_uah"):
        add("share", _money(str(record["share_uah"])))
    add("citizenship", record.get("citizenship"))
    add("aliases", record.get("aliases"))
    add("birth_dates", record.get("birth_dates"))
    add("birth", record.get("birth"))
    add("countries", record.get("countries"))
    add("datasets", record.get("datasets"))
    add("sanctions", record.get("sanctions"))
    appointments = record.get("appointments")
    if isinstance(appointments, list) and appointments:
        add(
            "appointments",
            [
                f"{a.get('company')} ({a.get('number')}), {a.get('role')}, "
                f"{a.get('appointed_on')} - {a.get('resigned_on') or '...'}"
                for a in appointments
            ],
        )
    breaches = record.get("breaches")
    if isinstance(breaches, list) and breaches:
        add(
            "breaches",
            [
                f"{b.get('title')} ({b.get('domain')}), {b.get('breach_date')}: "
                + ", ".join(str(item) for item in b.get("data_classes") or [])
                + (" [fabricated]" if b.get("fabricated") else "")
                for b in breaches
                if isinstance(b, Mapping)
            ],
        )
    add("court", record.get("court"))
    add("date_filed", record.get("date_filed"))
    add("docket", record.get("docket_number"))
    add("url", record.get("url"))
    add("profile", record.get("profile_url"))
    add("account_created", record.get("created_on"))
    if record.get("looked_up_as") not in (None, record.get("username")):
        add("looked_up_as", record.get("looked_up_as"))
    return facts


def _money(amount: str) -> str:
    """Hryvnias with a space between thousands, as both languages accept: "350 000 UAH"."""
    whole, _, cents = amount.partition(".")
    grouped = f"{int(whole):,}".replace(",", "\u00a0") if whole.lstrip("-").isdigit() else whole
    return f"{grouped}{'.' + cents if cents.strip('0') else ''} UAH"


def _step(step: Mapping[str, Any]) -> tuple[str, str]:
    if step.get("relation") == "co_owner":
        return "co_owner", str(step.get("name"))
    return str(step.get("relation")), f"{step.get('organisation')} ({step.get('identifier')})"


def _sources(policy: Policy, outcomes: Mapping[str, Any]) -> list[model.SourceStatus]:
    lines = []
    for source_id in SCREENING_SOURCES:
        source = policy.source(source_id)
        outcome = outcomes.get(source_id, {"status": "skipped", "reason": "not_run"})
        results = outcome.get("matches")
        if results is not None:
            results = int(results) + int(outcome.get("linked_matches", 0))
        snapshot = outcome.get("snapshot")
        lines.append(
            model.SourceStatus(
                label=source.label,
                status=str(outcome.get("status")),
                reason=outcome.get("reason"),
                reliability=source.reliability.value,
                results=int(results) if results is not None else None,
                snapshot=str(snapshot) if snapshot else None,
            )
        )
    return lines


def _evidence(session: Session, numbering: _Numbering) -> list[model.EvidenceItem]:
    if not numbering.refs:
        return []
    rows = {
        row.id: row
        for row in session.scalars(select(Evidence).where(Evidence.id.in_(numbering.refs)))
    }
    return [
        model.EvidenceItem(
            ref,
            rows[evidence_id].description,
            rows[evidence_id].kind,
            rows[evidence_id].source,
            rows[evidence_id].locator,
            rows[evidence_id].retrieved_at,
            rows[evidence_id].sha256,
        )
        for evidence_id, ref in numbering.refs.items()
        if evidence_id in rows
    ]


def _monitoring(
    session: Session,
    policy: Policy,
    case_id: uuid.UUID,
    users: Mapping[uuid.UUID, str],
    numbering: _Numbering,
    captures: Sequence[Capture],
) -> model.Monitoring | None:
    watch = session.get(Watch, case_id)
    if watch is None:
        return None
    runs = list(
        session.scalars(
            select(MonitorRun).where(MonitorRun.case_id == case_id).order_by(MonitorRun.started_at)
        )
    )
    saved: dict[uuid.UUID, list[uuid.UUID]] = {}
    for capture in captures:
        if capture.hit_id is not None:
            saved.setdefault(capture.hit_id, []).append(capture.screenshot_id)
    found = list(
        session.scalars(
            select(Hit)
            .where(Hit.case_id == case_id)
            .order_by(Hit.published_at.desc().nulls_last(), Hit.title)
        )
    )
    items = {hit.id: _hit(policy, hit, users, numbering, saved.get(hit.id, [])) for hit in found}
    return model.Monitoring(
        interval_hours=watch.interval_hours,
        ends_on=watch.ends_on,
        active=watch.active,
        stopped_reason=watch.stopped_reason,
        runs=len(runs),
        covered_from=runs[0].period_from if runs else None,
        covered_to=runs[-1].period_to if runs else None,
        lines=[_monitor_line(policy, source, runs) for source in watch.sources],
        relevant=[items[h.id] for h in found if h.status == "relevant"],
        dismissed=[items[h.id] for h in found if h.status == "irrelevant"],
        pending=[items[h.id] for h in found if h.status == "pending"],
    )


def _monitor_line(policy: Policy, source_id: str, runs: Sequence[MonitorRun]) -> model.MonitorLine:
    source = policy.source(source_id)
    outcomes = [run.sources.get(source_id, {}) for run in runs]
    ok = [o for o in outcomes if o.get("status") == "ok"]
    skipped = [o for o in outcomes if o.get("status") == "skipped"]
    return model.MonitorLine(
        label=source.label,
        reliability=source.reliability.value,
        runs=len(outcomes),
        runs_ok=len(ok),
        runs_failed=sum(1 for o in outcomes if o.get("status") == "failed"),
        skip_reason=str(skipped[-1].get("reason")) if skipped and not ok else None,
        items=sum(int(o.get("items", 0)) for o in ok),
        hits=sum(int(o.get("hits", 0)) for o in ok),
    )


def _hit(
    policy: Policy,
    hit: Hit,
    users: Mapping[uuid.UUID, str],
    numbering: _Numbering,
    screenshots: Sequence[uuid.UUID],
) -> model.HitItem:
    return model.HitItem(
        source=policy.source(hit.source).label,
        title=hit.title,
        url=hit.url,
        published_at=hit.published_at,
        snippet=hit.snippet,
        target=hit.target,
        band=hit.band,
        score=f"{hit.score:.2f}",
        reasons=[
            model.Reason(
                str(reason["code"]), {k: str(v) for k, v in dict(reason.get("values", {})).items()}
            )
            for reason in hit.reasons
        ],
        status=hit.status,
        decided_by=users.get(hit.decided_by) if hit.decided_by else None,
        decided_at=hit.decided_at,
        note=hit.decision_note,
        evidence=numbering.ref(hit.evidence_id) or "",
        captures=[ref for shot in screenshots if (ref := numbering.ref(shot))],
    )


def _preview(blobs: BlobStore | None, sha256: str | None) -> str:
    """The screenshot's preview as base64, read through the store's integrity check."""
    if blobs is None or sha256 is None:
        return ""
    return base64.b64encode(preview_png(blobs.get(sha256))).decode("ascii")


def _capture(
    capture: Capture,
    users: Mapping[uuid.UUID, str],
    numbering: _Numbering,
    preview: str,
) -> model.CaptureItem:
    screenshot = numbering.ref(capture.screenshot_id) or ""
    html = numbering.ref(capture.html_id) or ""
    return model.CaptureItem(
        title=capture.title,
        url=capture.url,
        final_url=capture.final_url,
        captured_at=capture.captured_at,
        http_status=capture.http_status,
        complete=capture.complete,
        truncated=capture.truncated,
        refused_requests=capture.refused_requests,
        screenshot=screenshot,
        html=html,
        preview=preview,
        archive_state=capture.archive_state,
        archive_url=capture.archive_url,
        archived_at=capture.archived_at,
        archive_note=capture.archive_note,
        requested_by=users.get(capture.requested_by, "?"),
    )


def _images(
    session: Session,
    case_id: uuid.UUID,
    users: Mapping[uuid.UUID, str],
    numbering: _Numbering,
    blobs: BlobStore | None,
) -> list[model.ImageItem]:
    rows = list(
        session.scalars(
            select(Image).where(Image.case_id == case_id).order_by(Image.added_at, Image.id)
        )
    )
    if not rows:
        return []
    previews = [r.preview_id for r in rows] + [r.thumbnail_id for r in rows if r.thumbnail_id]
    digests = {
        evidence_id: digest
        for evidence_id, digest in session.execute(
            select(Evidence.id, Evidence.sha256).where(Evidence.id.in_(previews))
        )
    }
    hit_ids = [r.hit_id for r in rows if r.hit_id]
    titles = {
        hit_id: title
        for hit_id, title in session.execute(select(Hit.id, Hit.title).where(Hit.id.in_(hit_ids)))
    }
    return [_image(row, users, numbering, _Pictures(blobs, digests), titles) for row in rows]


@dataclass(frozen=True)
class _Pictures:
    blobs: BlobStore | None
    digests: Mapping[uuid.UUID, str]

    def base64(self, evidence_id: uuid.UUID | None) -> str:
        """A stored PNG as base64, read through the store's integrity check; empty without
        a store. The PNG was encoded by the inspector, so it is embedded as it is."""
        digest = self.digests.get(evidence_id) if evidence_id else None
        if self.blobs is None or digest is None:
            return ""
        return base64.b64encode(self.blobs.get(digest)).decode("ascii")


def _image(
    image: Image,
    users: Mapping[uuid.UUID, str],
    numbering: _Numbering,
    pictures: _Pictures,
    titles: Mapping[uuid.UUID, str],
) -> model.ImageItem:
    provenance, depicts = Provenance(image.provenance), Depicts(image.depicts)
    codes = {entry["code"] for entry in image.signals}
    differs = SignalCode.THUMBNAIL_DIFFERS.value in codes and image.thumbnail_id is not None
    return model.ImageItem(
        file_name=image.file_name,
        provenance=image.provenance,
        depicts=image.depicts,
        note=image.note,
        source_url=image.source_url,
        hit_title=titles.get(image.hit_id) if image.hit_id else None,
        format=image.format,
        width=image.width,
        height=image.height,
        size_bytes=int(image.facts.get("size_bytes", 0)),
        facts=_image_facts(image),
        map_url=None if _private(image) else _map_url(image.facts.get("gps")),
        signals=[
            model.ImageSignalItem(
                str(entry["code"]),
                {k: str(v) for k, v in dict(entry.get("values", {})).items()},
                SignalCode(entry["code"]) in WARNINGS,
            )
            for entry in image.signals
        ],
        search_links=[
            (link.engine, link.url)
            for link in reverse_search_links(provenance, depicts, image.source_url)
        ],
        search_withheld=reverse_search_withheld(provenance, depicts),
        status=image.status,
        decided_by=users.get(image.decided_by) if image.decided_by else None,
        decided_at=image.decided_at,
        decision_note=image.decision_note,
        added_by=users.get(image.added_by, "?"),
        added_at=image.added_at,
        evidence=numbering.ref(image.evidence_id) or "",
        thumbnail_evidence=numbering.ref(image.thumbnail_id) if differs else None,
        preview=pictures.base64(image.preview_id),
        thumbnail=pictures.base64(image.thumbnail_id) if differs else None,
    )


def _image_facts(image: Image) -> list[tuple[str, str | Label]]:
    facts = image.facts
    shown: list[tuple[str, str | Label]] = []
    camera = " ".join(p for p in (facts.get("camera_make"), facts.get("camera_model")) if p)
    if camera:
        shown.append(("camera", camera))
    shown += [(key, str(facts[key])) for key in ("software", "creator_tool") if facts.get(key)]
    if facts.get("history"):
        shown.append(("history", "; ".join(facts["history"])))
    if facts.get("taken_at"):
        shown.append(("taken_at", _exif_when(facts["taken_at"], facts.get("offset"))))
    if facts.get("modified_at"):
        shown.append(("modified_at", _exif_when(facts["modified_at"], None)))
    gps = facts.get("gps")
    if gps and _private(image):
        shown.append(("gps", WITHHELD_POSITION))
    elif gps:
        altitude = gps.get("altitude_m")
        shown.append(
            (
                "gps",
                f"{gps['lat']:.5f}, {gps['lon']:.5f}"
                + (f", {altitude} m" if altitude is not None else ""),
            )
        )
    place = facts.get("place") or {}
    if place.get("names"):
        shown.append(("country", Label(*place["names"])))
    if facts.get("decoder_notes"):
        shown.append(("decoder_notes", "; ".join(facts["decoder_notes"])))
    shown.append(
        (
            "fingerprints",
            f"a {image.average_hash} / d {image.difference_hash} / p {image.perceptual_hash}",
        )
    )
    return shown


WITHHELD_POSITION = Label(
    "не показано: це власне фото кандидата; координати збережено в доказах",
    "not shown: the candidate's own photo; the coordinates are kept in the evidence",
)


def _private(image: Image) -> bool:
    """A photo the candidate sent usually shows where they live: the report gives its
    country, not its coordinates."""
    return image.provenance == Provenance.SUBMITTED.value


def _exif_when(text: str, offset: str | None) -> str:
    moment = exif_time(text)
    shown = f"{moment:%Y-%m-%d %H:%M:%S}" if moment else text
    return f"{shown} ({offset})" if offset else shown


def _map_url(gps: Any) -> str | None:
    if not isinstance(gps, dict):
        return None
    lat, lon = float(gps["lat"]), float(gps["lon"])
    return (
        f"https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lon:.6f}#map=15/{lat:.6f}/{lon:.6f}"
    )
