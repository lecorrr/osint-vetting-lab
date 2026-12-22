"""The /v1 routes for a case's online presence: the usernames and websites it looks at,
what records said about the websites, the search plan and the log of searches run."""

import uuid

from fastapi import APIRouter, status

from vetlab.api import schemas
from vetlab.api.routes import ActorDep, ClockDep, WiringDep
from vetlab.core.search import ENGINES
from vetlab.db.tables import Identifier, SearchLogEntry
from vetlab.services import cases, identifiers, searches
from vetlab.services.identifiers import IdentifierKind, NewIdentifier
from vetlab.services.presence import website_views
from vetlab.services.searches import CasePlan, LogKind, LogOutcome, NewLogEntry

router = APIRouter(prefix="/v1")


@router.post("/cases/{case_id}/identifiers", status_code=status.HTTP_201_CREATED)
def add_identifier(
    case_id: uuid.UUID,
    body: schemas.IdentifierIn,
    actor: ActorDep,
    wiring: WiringDep,
    clock: ClockDep,
) -> schemas.IdentifierOut:
    new = NewIdentifier(IdentifierKind(body.kind), body.value, body.note)
    with wiring.sessions.begin() as session:
        return identifier_out(identifiers.add_identifier(session, actor, case_id, new, clock()))


@router.get("/cases/{case_id}/identifiers")
def list_identifiers(
    case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep
) -> list[schemas.IdentifierOut]:
    with wiring.sessions() as session:
        return [identifier_out(i) for i in identifiers.list_identifiers(session, actor, case_id)]


@router.get("/cases/{case_id}/websites")
def list_websites(
    case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep
) -> list[schemas.WebsiteOut]:
    """What the last screening found about each website in the case."""
    with wiring.sessions() as session:
        case = cases.visible_case(session, actor, case_id)
        screening = cases.latest_screening(session, case.id)
        if screening is None:
            return []
        views = website_views(session, case.id, screening.id)
        return [
            schemas.WebsiteOut(
                domain=view.domain,
                origin=view.origin,
                note=view.note,
                organisations=list(view.organisations),
                registration=view.record.registration,
                registration_evidence_id=view.record.registration_evidence_id,
                certificates=view.record.certificates,
                certificates_evidence_id=view.record.certificates_evidence_id,
                archive=view.record.archive,
                archive_evidence_id=view.record.archive_evidence_id,
                archive_links=[
                    schemas.ArchiveLinkOut(kind=link.kind, url=link.url)
                    for link in view.archive_links
                ],
            )
            for view in views
        ]


@router.get("/cases/{case_id}/search-plan")
def search_plan(case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep) -> schemas.SearchPlanOut:
    with wiring.sessions() as session:
        plan = searches.case_plan(session, actor, case_id, wiring.settings.policy)
        return plan_out(plan)


@router.post("/cases/{case_id}/search-log", status_code=status.HTTP_201_CREATED)
def log_search(
    case_id: uuid.UUID,
    body: schemas.SearchLogIn,
    actor: ActorDep,
    wiring: WiringDep,
    clock: ClockDep,
) -> schemas.SearchLogOut:
    entry = NewLogEntry(
        LogKind(body.kind),
        body.target,
        LogOutcome(body.outcome),
        body.query,
        body.plan_key,
        body.note,
    )
    with wiring.sessions.begin() as session:
        row = searches.log_search(session, actor, case_id, entry, wiring.settings.policy, clock())
        return log_out(row)


@router.get("/cases/{case_id}/search-log")
def search_log(
    case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep
) -> list[schemas.SearchLogOut]:
    with wiring.sessions() as session:
        return [log_out(row) for row in searches.search_log(session, actor, case_id)]


def identifier_out(identifier: Identifier) -> schemas.IdentifierOut:
    return schemas.IdentifierOut(
        id=identifier.id,
        kind=identifier.kind,
        value=identifier.value,
        origin=identifier.origin,
        note=identifier.note,
        added_by=identifier.added_by,
        added_at=identifier.added_at,
    )


def log_out(row: SearchLogEntry) -> schemas.SearchLogOut:
    return schemas.SearchLogOut(
        id=row.id,
        kind=row.kind,
        target=row.target,
        query=row.query,
        plan_key=row.plan_key,
        outcome=row.outcome,
        note=row.note,
        run_by=row.run_by,
        run_at=row.run_at,
    )


def plan_out(plan: CasePlan) -> schemas.SearchPlanOut:
    return schemas.SearchPlanOut(
        engines=[
            schemas.EngineOut(id=engine.id, label=engine.label, docs=engine.docs)
            for engine in ENGINES.values()
        ],
        groups=[
            schemas.SearchGroupOut(
                template=template.id,
                label=dict(template.label),
                language=template.language,
                queries=[
                    schemas.PlannedQueryOut(
                        key=query.key,
                        text=query.text,
                        logged=query.key in plan.logged,
                        renderings=[
                            schemas.RenderingOut(
                                engine=item.engine,
                                query=item.query,
                                url=item.url,
                                declined=item.declined,
                                dropped_language=item.dropped_language,
                            )
                            for item in query.renderings
                        ],
                    )
                    for query in queries
                ],
            )
            for template, queries in plan.searches.groups
        ],
        profiles=[
            schemas.ProfileLinkOut(
                key=link.key,
                platform=link.platform.id,
                label=link.platform.label,
                username=link.username,
                url=link.url,
                logged=link.key in plan.logged,
            )
            for link in plan.profiles
        ],
        unlogged_queries=plan.unlogged_queries,
        unlogged_profiles=plan.unlogged_profiles,
    )
