"""Connections built from real screenings of the fictional candidates, over services and
HTTP: what the analyst's decisions change, who may see a graph, and the audited exports."""

import io
import uuid
import zipfile
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta

import pytest
from defusedxml import ElementTree as ET
from sqlalchemy import select
from starlette.testclient import TestClient

from tests.integration.conftest import make_user
from tests.integration.helpers import decide, matches_of, open_case, screen
from vetlab.api.app import create_app
from vetlab.blobs import EvidenceIntegrityError
from vetlab.core.graph import CANDIDATE, Basis, Flag, Graph, LinkStatus, NodeKind, Relation
from vetlab.db.tables import AuditEntry, Evidence
from vetlab.errors import InvalidInputError, NotFoundError
from vetlab.services import cases, hits, monitoring
from vetlab.services.cases import ConsentInput, NewCase, NewSubject
from vetlab.services.graph import case_graph, export_graph
from vetlab.services.monitoring import MonitorTools, WatchInput
from vetlab.services.screening import ScreeningTools
from vetlab.services.users import Actor, Role
from vetlab.settings import Settings
from vetlab.synthetic.world import BOREI, NORTHGATE, World
from vetlab.wiring import Wiring

pytestmark = pytest.mark.usefixtures("imported")


def graph_of(wiring: Wiring, actor: Actor, case_id: uuid.UUID) -> Graph:
    with wiring.sessions() as session:
        return case_graph(session, actor, case_id, wiring.settings.policy, wiring.blobs).graph


def decide_all(
    wiring: Wiring,
    actor: Actor,
    case_id: uuid.UUID,
    clock: Callable[[], datetime],
    confirm: Callable[[str], bool] = lambda title: True,
) -> None:
    for match in matches_of(wiring, actor, case_id):  # parents come first
        title = str(match.record.get("case_name") or match.record.get("name"))
        decide(wiring, actor, case_id, match, confirm(title), clock)


def key_of(graph: Graph, text: str, kind: NodeKind | None = None) -> str:
    (key,) = [
        key for key, node in graph.nodes.items() if text in node.label and kind in (None, node.kind)
    ]
    return key


def test_a_stake_leads_to_a_sanctioned_co_founder_once_the_listing_is_confirmed(
    wiring: Wiring, tools: ScreeningTools, world: World, clock: Callable[[], datetime]
) -> None:
    analyst, _ = make_user(wiring, Role.ANALYST)
    case_id = open_case(wiring, analyst, world.candidate("ostapchuk"))
    screen(wiring, tools, analyst, case_id, clock)
    borei = f"UA-EDR:{BOREI}"

    undecided = graph_of(wiring, analyst, case_id)
    links = undecided.edge(CANDIDATE, borei).links  # type: ignore[union-attr]
    assert {(link.relation, link.status) for link in links} == {
        (Relation.FOUNDER, LinkStatus.UNCONFIRMED),
        (Relation.BENEFICIAL_OWNER, LinkStatus.UNCONFIRMED),
    }
    owner = key_of(undecided, "СЄВЄРНИЙ КОНТУР")
    assert undecided.nodes[owner].risks == [Flag.HOSTILE_STATE]  # the register says where
    (path,) = undecided.risk_paths()
    assert path.keys == (CANDIDATE, borei, owner)
    assert path.weak_steps == 1  # the candidate's own match is not decided yet

    decide_all(wiring, analyst, case_id, clock)
    decided = graph_of(wiring, analyst, case_id)
    (path,) = decided.risk_paths()
    assert path.firm
    listed = decided.nodes[owner]
    assert listed.risks == [Flag.SANCTIONED, Flag.HOSTILE_STATE]
    assert listed.details["listed_as"] == "Severny Kontur JSC"
    assert len(listed.evidence) == 1  # the listing the flag rests on
    assert decided.nodes[borei].details["undeclared"] == "yes"

    altair = key_of(decided, "АЛЬТАЇР")
    claim = decided.edge(CANDIDATE, altair)
    assert claim is not None
    assert [(link.basis, link.status) for link in claim.links] == [
        (Basis.CLAIM, LinkStatus.UNVERIFIED)  # registers do not list employees
    ]
    assert any(
        edge.target == altair and edge.source.startswith("person:") for edge in decided.edges
    )


def test_relevant_mentions_are_counted_on_the_person_and_the_company(
    wiring: Wiring,
    tools: ScreeningTools,
    monitor: MonitorTools,
    world: World,
    clock: Callable[[], datetime],
) -> None:
    analyst, _ = make_user(wiring, Role.ANALYST)
    case_id = open_case(wiring, analyst, world.candidate("ostapchuk"))
    screen(wiring, tools, analyst, case_id, clock)
    decide_all(wiring, analyst, case_id, clock)
    watch = WatchInput(monitoring.MONITOR_SOURCES, 24, clock().date() + timedelta(days=30))
    with wiring.sessions.begin() as session:
        monitoring.set_watch(session, analyst, case_id, watch, monitor, clock())
        monitoring.run_now(session, analyst, case_id, monitor, clock)
    with wiring.sessions.begin() as session:
        for hit in hits.list_hits(session, analyst, case_id):
            relevant = hit.band != "weak" and "Polissia" not in hit.title  # not the footballer
            reason = "Read against the register record and the candidate's file."
            hits.decide_hit(
                session, analyst, case_id, hit.id, relevant=relevant, reason=reason, now=clock()
            )
    graph = graph_of(wiring, analyst, case_id)
    assert graph.nodes[CANDIDATE].mentions == 2
    assert graph.nodes[f"UA-EDR:{BOREI}"].mentions == 1


def test_a_rejected_match_leaves_nothing_behind_not_even_a_listing_found_through_it(
    wiring: Wiring, tools: ScreeningTools, world: World, clock: Callable[[], datetime]
) -> None:
    analyst, _ = make_user(wiring, Role.ANALYST)
    case_id = open_case(wiring, analyst, world.candidate("ostapchuk"))
    screen(wiring, tools, analyst, case_id, clock)
    decide_all(wiring, analyst, case_id, clock)  # the listing too
    for match in matches_of(wiring, analyst, case_id):
        if match.parent_id is None and match.source == "ua_edr":
            decide(wiring, analyst, case_id, match, False, clock)  # the analyst thinks again
    graph = graph_of(wiring, analyst, case_id)
    assert f"UA-EDR:{BOREI}" not in graph.nodes
    assert not any("СЄВЄРНИЙ КОНТУР" in node.label for node in graph.nodes.values())
    assert graph.risk_paths() == []


def test_a_confirmed_listing_flags_the_candidate_and_a_co_founder(
    wiring: Wiring, tools: ScreeningTools, world: World, clock: Callable[[], datetime]
) -> None:
    """Both namesakes confirmed, against the demo's judgement, to see both flags drawn."""
    analyst, _ = make_user(wiring, Role.ANALYST)
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    screen(wiring, tools, analyst, case_id, clock)
    decide_all(wiring, analyst, case_id, clock)
    graph = graph_of(wiring, analyst, case_id)
    candidate = graph.nodes[CANDIDATE]
    assert candidate.risks == [Flag.SANCTIONED]
    assert candidate.details["listed_as"] == "Oksana LISHCHINSKAYA"
    kravets = key_of(graph, "Кравець", NodeKind.PERSON)
    assert graph.nodes[kravets].risks == [Flag.SANCTIONED]
    (path,) = graph.risk_paths()  # the candidate's own listing is a flag, not a path
    assert path.keys[-1] == kravets
    assert len(path.steps) == 2


def test_a_uk_officer_s_appointments_become_links(
    wiring: Wiring, tools: ScreeningTools, clock: Callable[[], datetime]
) -> None:
    analyst, _ = make_user(wiring, Role.ANALYST)
    subject = NewSubject(
        "Хейл", "Джонатан", None, "Hale", "Jonathan", date(1979, 11, 3), ("GB",), False
    )
    with wiring.sessions.begin() as session:
        case_id = cases.create_case(
            session,
            analyst,
            NewCase("Engineer", "Vetting (test)", "Consent", None, subject, ()),
            clock(),
        )
        cases.record_consent(
            session,
            analyst,
            case_id,
            ConsentInput(clock().date(), ("company_registers",), None),
            blobs=wiring.blobs,
            policy=wiring.settings.policy,
            now=clock(),
        )
    screen(wiring, tools, analyst, case_id, clock)
    edge = graph_of(wiring, analyst, case_id).edge(CANDIDATE, f"GB-COH:{NORTHGATE}")
    assert edge is not None
    (link,) = edge.links
    assert (link.relation, link.status, link.start) == (
        Relation.DIRECTOR,
        LinkStatus.UNCONFIRMED,
        "2021-06-02",
    )


@pytest.mark.parametrize(
    ("candidate", "description", "body", "message"),
    [
        ("ostapchuk", "Company record", b"not json", "not a register record"),
        ("ostapchuk", "Company record", b'{"record": []}', "not a register record"),
        ("savchyn", "Company officers", b'{"items": "none"}', "not an officer list"),
        ("savchyn", "Company profile", b"{}", "not a company profile"),
    ],
)
def test_a_stored_document_that_is_not_what_it_says_stops_the_graph(
    wiring: Wiring,
    tools: ScreeningTools,
    world: World,
    clock: Callable[[], datetime],
    candidate: str,
    description: str,
    body: bytes,
    message: str,
) -> None:
    analyst, _ = make_user(wiring, Role.ANALYST)
    case_id = open_case(wiring, analyst, world.candidate(candidate))
    screen(wiring, tools, analyst, case_id, clock)
    with wiring.sessions.begin() as session:
        stored = session.scalars(
            select(Evidence).where(Evidence.case_id == case_id, Evidence.description == description)
        ).first()
        assert stored is not None
        stored.sha256 = wiring.blobs.put(body)
    with pytest.raises(EvidenceIntegrityError, match=message):
        graph_of(wiring, analyst, case_id)


def test_an_invented_history_and_a_lawsuit(
    wiring: Wiring, tools: ScreeningTools, world: World, clock: Callable[[], datetime]
) -> None:
    analyst, _ = make_user(wiring, Role.ANALYST)
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    screen(wiring, tools, analyst, case_id, clock)
    assert graph_of(wiring, analyst, case_id).risk_paths() == []  # no court case decided yet

    decide_all(wiring, analyst, case_id, clock, confirm=lambda title: "Brightline" in title)
    graph = graph_of(wiring, analyst, case_id)
    northgate = f"GB-COH:{NORTHGATE}"
    stated = graph.edge(CANDIDATE, northgate)
    assert stated is not None
    assert [link.status for link in stated.links] == [LinkStatus.CONTRADICTED]
    officers = {
        (graph.nodes[edge.source].label, edge.links[0].relation)
        for edge in graph.edges
        if edge.target == northgate and edge.source != CANDIDATE
    }
    assert officers == {
        ("Jonathan Peter Hale", Relation.DIRECTOR),
        ("Rahul Amin", Relation.SECRETARY),
    }
    assert graph.nodes[northgate].details["registered"] == "2021-06-02"

    lawsuit = key_of(graph, "Brightline Ledger Inc. v. Savchyn")
    assert graph.nodes[lawsuit].kind is NodeKind.COURT_CASE
    assert graph.nodes[lawsuit].risks == [Flag.LITIGATION]
    employer = key_of(graph, "Brightline Ledger Inc", NodeKind.ORGANISATION)
    assert graph.nodes[employer].country == "US"  # the claim and the court case: one company
    assert graph.edge(employer, lawsuit) is not None
    assert [path.keys for path in graph.risk_paths()] == [(CANDIDATE, lawsuit)]
    assert not any("Ortega" in node.label for node in graph.nodes.values())


def test_only_those_who_may_see_the_case_get_its_graph(
    wiring: Wiring, world: World, clock: Callable[[], datetime]
) -> None:
    analyst, _ = make_user(wiring, Role.ANALYST)
    other, _ = make_user(wiring, Role.ANALYST)
    supervisor, _ = make_user(wiring, Role.SUPERVISOR)
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    with pytest.raises(NotFoundError, match="no such case"):
        graph_of(wiring, other, case_id)
    unscreened = graph_of(wiring, supervisor, case_id)  # the stated history, nothing checked
    assert {link.status for edge in unscreened.edges for link in edge.links} == {
        LinkStatus.UNVERIFIED
    }
    with wiring.sessions.begin() as session, pytest.raises(InvalidInputError, match="gexf"):
        export_graph(
            session,
            analyst,
            case_id,
            wiring.settings.policy,
            wiring.blobs,
            fmt="dot",
            now=clock(),
        )


@pytest.fixture(scope="module")
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def test_the_api_serves_the_graph_paths_and_audited_exports(
    client: TestClient,
    wiring: Wiring,
    tools: ScreeningTools,
    world: World,
    clock: Callable[[], datetime],
) -> None:
    analyst, key = make_user(wiring, Role.ANALYST)
    headers = {"Authorization": f"Bearer {key}"}
    case_id = open_case(wiring, analyst, world.candidate("ostapchuk"))
    screen(wiring, tools, analyst, case_id, clock)
    decide_all(wiring, analyst, case_id, clock)

    body = client.get(f"/v1/cases/{case_id}/graph", headers=headers).json()
    nodes = {node["key"]: node for node in body["nodes"]}
    assert nodes[CANDIDATE]["distance"] == 0
    assert (nodes[CANDIDATE]["x"], nodes[CANDIDATE]["y"]) == (0.0, 0.0)
    (risk,) = body["risk_paths"]
    assert risk["firm"]
    owner = risk["keys"][-1]
    assert nodes[owner]["flags"] == ["hostile_state", "sanctioned"]
    assert [step["forward"] for step in risk["steps"]] == [True, False]

    paths = client.get(
        f"/v1/cases/{case_id}/graph/paths", params={"to": owner}, headers=headers
    ).json()
    assert paths[0]["keys"] == risk["keys"]
    missing = client.get(f"/v1/cases/{case_id}/graph/paths", params={"to": "x"}, headers=headers)
    assert missing.status_code == 404

    reference = body["reference"]
    gexf = client.get(f"/v1/cases/{case_id}/graph/export", headers=headers)
    assert gexf.headers["content-disposition"] == (
        f'attachment; filename="{reference}-connections.gexf"'
    )
    assert len(ET.fromstring(gexf.content).findall(".//{http://gexf.net/1.3}node")) == len(nodes)
    maltego = client.get(
        f"/v1/cases/{case_id}/graph/export", params={"format": "maltego"}, headers=headers
    )
    assert maltego.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(maltego.content)) as archive:
        assert "README.txt" in archive.namelist()
    refused = client.get(
        f"/v1/cases/{case_id}/graph/export", params={"format": "dot"}, headers=headers
    )
    assert refused.status_code == 422
    with wiring.sessions() as session:
        exported = session.scalars(
            select(AuditEntry.details).where(
                AuditEntry.case_id == case_id, AuditEntry.action == "graph.exported"
            )
        ).all()
    assert sorted(entry["format"] for entry in exported) == ["gexf", "maltego"]
    assert all(entry["nodes"] == len(nodes) for entry in exported)

    alone = client.post(
        "/v1/cases",
        json={
            "position": "Smoke",
            "purpose": "A case with nothing in it yet",
            "legal_basis": "Test",
            "subject": {
                "surname": "Тест",
                "given_name": "Тест",
                "birth_date": "1990-01-01",
                "citizenships": ["UA"],
            },
        },
        headers=headers,
    ).json()["id"]
    lonely = client.get(f"/v1/cases/{alone}/graph", headers=headers).json()
    assert [node["key"] for node in lonely["nodes"]] == [CANDIDATE]
    assert lonely["screened_at"] is None
    assert lonely["risk_paths"] == []
    blank = client.get(f"/v1/cases/{alone}/graph/export", headers=headers)
    assert b'xmlns="http://gexf.net/1.3"' in blank.content  # what CI checks in the image

    other = {"Authorization": f"Bearer {make_user(wiring, Role.ANALYST)[1]}"}
    for path in ("/graph", "/graph/paths?to=candidate", "/graph/export"):
        assert client.get(f"/v1/cases/{case_id}{path}", headers=other).status_code == 404
    assert client.get(f"/v1/cases/{case_id}/graph").status_code == 401
