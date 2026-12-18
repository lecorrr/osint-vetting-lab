"""The /v1 routes for a case's connections: the graph, the paths through it, and the files
for Gephi and Maltego. Each reads what the case already holds; none searches anything."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response

from vetlab.api import schemas
from vetlab.api.routes import ActorDep, ClockDep, LimiterDep, WiringDep
from vetlab.core.graph import CANDIDATE, Path, radial_layout
from vetlab.errors import NotFoundError
from vetlab.services.graph import CaseGraph, case_graph, export_graph

router = APIRouter(prefix="/v1")


@router.get("/cases/{case_id}/graph")
def graph(case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep) -> schemas.GraphOut:
    built = _build(case_id, actor, wiring)
    found = built.graph
    distance = found.distances(CANDIDATE)
    places = radial_layout(found)
    return schemas.GraphOut(
        reference=built.reference,
        screened_at=built.screened_at,
        nodes=[
            schemas.NodeOut(
                key=node.key,
                kind=node.kind.value,
                label=node.label,
                identifier=node.identifier,
                country=node.country,
                flags=sorted(flag.value for flag in node.flags),
                details=dict(sorted(node.details.items())),
                mentions=node.mentions,
                evidence=[uuid.UUID(item) for item in node.evidence],
                distance=distance.get(node.key),
                x=round(places.get(node.key, (0.0, 0.0))[0], 4),
                y=round(places.get(node.key, (0.0, 0.0))[1], 4),
            )
            for node in sorted(found.nodes.values(), key=lambda node: node.key)
        ],
        edges=[
            schemas.EdgeOut(
                source=edge.source,
                target=edge.target,
                firm=edge.firm,
                links=[
                    schemas.LinkOut(
                        relation=link.relation.value,
                        basis=link.basis.value,
                        status=link.status.value,
                        firm=link.firm,
                        share_percent=link.share_percent,
                        start=link.start,
                        end=link.end,
                        evidence=[uuid.UUID(item) for item in link.evidence],
                    )
                    for link in edge.links
                ],
            )
            for edge in found.edges
        ],
        risk_paths=[_path_out(path) for path in found.risk_paths()],
    )


@router.get("/cases/{case_id}/graph/paths")
def paths(
    case_id: uuid.UUID,
    to: Annotated[schemas.NodeKey, Query()],
    actor: ActorDep,
    wiring: WiringDep,
) -> list[schemas.PathOut]:
    """The shortest ways from the candidate to one node, firm ones first."""
    found = _build(case_id, actor, wiring).graph
    if to not in found.nodes:
        raise NotFoundError("no such node in this case's graph")
    return [_path_out(path) for path in found.paths(CANDIDATE, to)]


@router.get("/cases/{case_id}/graph/export")
def export(
    case_id: uuid.UUID,
    actor: ActorDep,
    wiring: WiringDep,
    clock: ClockDep,
    limiter: LimiterDep,
    fmt: Annotated[schemas.GraphFormat, Query(alias="format")] = "gexf",
) -> Response:
    limiter.check(f"export:{actor.id}")
    with wiring.sessions.begin() as session:
        exported = export_graph(
            session,
            actor,
            case_id,
            wiring.settings.policy,
            wiring.blobs,
            fmt=fmt,
            now=clock(),
        )
    return Response(
        exported.body,
        media_type=exported.media_type,
        headers={"Content-Disposition": f'attachment; filename="{exported.file_name}"'},
    )


def _build(case_id: uuid.UUID, actor: ActorDep, wiring: WiringDep) -> CaseGraph:
    with wiring.sessions() as session:
        return case_graph(session, actor, case_id, wiring.settings.policy, wiring.blobs)


def _path_out(path: Path) -> schemas.PathOut:
    return schemas.PathOut(
        keys=list(path.keys),
        firm=path.firm,
        weak_steps=path.weak_steps,
        steps=[
            schemas.StepOut(
                start=step.start,
                end=step.end,
                forward=step.forward,
                firm=step.edge.firm,
                relations=list(dict.fromkeys(link.relation.value for link in step.edge.links)),
            )
            for step in path.steps
        ],
    )
