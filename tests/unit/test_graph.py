"""The connections graph: what a node keeps, which paths count, and the layout."""

import itertools
import math
from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from vetlab.core.graph import (
    CANDIDATE,
    MAX_PATH_LENGTH,
    Basis,
    Flag,
    Graph,
    Link,
    LinkStatus,
    NodeKind,
    Relation,
    radial_layout,
)

FIRM = Link(Relation.FOUNDER, Basis.REGISTER, LinkStatus.CONFIRMED)
CLAIMED = Link(Relation.EMPLOYEE, Basis.CLAIM, LinkStatus.CONFIRMED)
UNDECIDED = Link(Relation.DIRECTOR, Basis.REGISTER, LinkStatus.UNCONFIRMED)


def chain(*keys: str, link: Link = FIRM) -> Graph:
    graph = Graph()
    for key in keys:
        graph.node(key, NodeKind.PERSON if key == CANDIDATE else NodeKind.ORGANISATION, key)
    for source, target in itertools.pairwise(keys):
        graph.link(source, target, link)
    return graph


def test_a_later_source_completes_a_node_and_never_overwrites_it() -> None:
    graph = Graph()
    graph.node("UA-EDR:1", NodeKind.ORGANISATION, "ТОВ «А»", details={"status": "зареєстровано"})
    node = graph.node(
        "UA-EDR:1",
        NodeKind.ORGANISATION,
        "Another label",
        identifier="UA-EDR:1",
        country="UA",
        flags=[Flag.SANCTIONED],
        details={"status": "припинено", "registered": "2019-10-08"},
    )
    assert node.label == "ТОВ «А»"
    assert (node.identifier, node.country) == ("UA-EDR:1", "UA")
    assert node.details == {"status": "зареєстровано", "registered": "2019-10-08"}
    graph.node("UA-EDR:1", NodeKind.ORGANISATION, "x", country="RU", flags=[Flag.PEP])
    assert node.country == "UA"
    assert node.flags == {Flag.SANCTIONED, Flag.PEP}
    assert node.risks == [Flag.SANCTIONED, Flag.PEP]


def test_links_need_both_nodes_and_are_kept_once() -> None:
    graph = chain(CANDIDATE, "a")
    with pytest.raises(KeyError, match=r"unknown nodes 'a' and 'nowhere'"):
        graph.link("a", "nowhere", FIRM)
    graph.link(CANDIDATE, "a", FIRM)
    graph.link(CANDIDATE, "a", CLAIMED)
    graph.link("a", "a", FIRM)  # a node is not linked to itself
    (edge,) = graph.edges
    assert edge.links == [FIRM, CLAIMED]
    assert graph.edge("a", CANDIDATE) is None  # edges keep their direction


def test_the_same_fact_from_two_documents_is_one_link_citing_both() -> None:
    graph = chain(CANDIDATE, "a", link=replace(FIRM, evidence=("e1",)))
    graph.link(CANDIDATE, "a", replace(FIRM, evidence=("e2", "e1")))
    graph.link(CANDIDATE, "a", replace(FIRM, share_percent=35.0, evidence=("e3",)))
    assert [link.evidence for link in graph.edges[0].links] == [("e1", "e2"), ("e3",)]


@pytest.mark.parametrize(
    ("link", "firm"),
    [
        (FIRM, True),
        (CLAIMED, False),  # a claim is never a record, even when a register agrees
        (UNDECIDED, False),
        (Link(Relation.EMPLOYEE, Basis.CLAIM, LinkStatus.CONTRADICTED), False),
        (Link(Relation.PARTY, Basis.COURT, LinkStatus.CONFIRMED), True),
    ],
)
def test_only_confirmed_records_are_firm(link: Link, firm: bool) -> None:
    assert link.firm is firm


def test_one_firm_link_makes_an_edge_firm() -> None:
    graph = chain(CANDIDATE, "a", link=CLAIMED)
    assert not graph.edges[0].firm
    graph.link(CANDIDATE, "a", FIRM)
    assert graph.edges[0].firm


def test_distances_follow_links_either_way() -> None:
    graph = chain(CANDIDATE, "a", "b")
    graph.node("c", NodeKind.PERSON, "c")
    graph.link("c", "b", FIRM)  # points inwards, still reached
    graph.node("alone", NodeKind.PERSON, "alone")
    assert graph.distances(CANDIDATE) == {CANDIDATE: 0, "a": 1, "b": 2, "c": 3}


def test_paths_are_the_shortest_with_firm_ones_first() -> None:
    graph = Graph()
    for key in (CANDIDATE, "weak", "strong", "goal", "detour"):
        graph.node(key, NodeKind.ORGANISATION, key)
    graph.link(CANDIDATE, "weak", CLAIMED)
    graph.link("weak", "goal", FIRM)
    graph.link(CANDIDATE, "strong", FIRM)
    graph.link("goal", "strong", FIRM)  # reached backwards
    graph.link(CANDIDATE, "detour", FIRM)
    found = graph.paths(CANDIDATE, "goal")
    assert [path.keys for path in found] == [
        (CANDIDATE, "strong", "goal"),
        (CANDIDATE, "weak", "goal"),
    ]
    assert [(path.firm, path.weak_steps) for path in found] == [(True, 0), (False, 1)]
    assert [step.forward for step in found[0].steps] == [True, False]
    assert graph.paths(CANDIDATE, "goal", limit=1) == found[:1]


@pytest.mark.parametrize(
    ("start", "goal", "max_length"),
    [
        (CANDIDATE, CANDIDATE, MAX_PATH_LENGTH),  # no path to oneself
        (CANDIDATE, "nowhere", MAX_PATH_LENGTH),
        ("nowhere", "d", MAX_PATH_LENGTH),
        (CANDIDATE, "d", 3),  # four hops away
        (CANDIDATE, "island", MAX_PATH_LENGTH),
    ],
)
def test_no_path_is_given_where_none_fits(start: str, goal: str, max_length: int) -> None:
    graph = chain(CANDIDATE, "a", "b", "c", "d")
    graph.node("island", NodeKind.PERSON, "island")
    assert graph.paths(start, goal, max_length) == []


def test_risk_paths_lead_to_each_flagged_node_nearest_first() -> None:
    graph = chain(CANDIDATE, "company", "owner", "far", "farther", "too far")
    graph.nodes["owner"].flags.add(Flag.SANCTIONED)
    graph.nodes["company"].flags.add(Flag.HOSTILE_STATE)
    graph.nodes["too far"].flags.add(Flag.PEP)  # five hops
    graph.nodes[CANDIDATE].flags.update({Flag.CANDIDATE, Flag.PEP})  # no path to oneself
    assert [path.keys[-1] for path in graph.risk_paths()] == ["company", "owner"]


def test_the_layout_puts_the_candidate_in_the_middle_and_rings_outwards() -> None:
    graph = chain(CANDIDATE, "a", "b")
    graph.node("c", NodeKind.PERSON, "c")
    graph.link(CANDIDATE, "c", FIRM)
    graph.node("island", NodeKind.PERSON, "island")
    places = radial_layout(graph)
    assert places[CANDIDATE] == (0.0, 0.0)
    radius = {key: round(math.hypot(*place), 6) for key, place in places.items()}
    assert radius == {
        CANDIDATE: 0.0,
        "a": round(1 / 3, 6),
        "c": round(1 / 3, 6),
        "b": 0.666667,
        "island": 1.0,
    }
    assert radial_layout(graph) == places  # the same every time
    assert radial_layout(Graph()) == {}


@st.composite
def graphs(draw: st.DrawFn) -> Graph:
    size = draw(st.integers(min_value=1, max_value=9))
    keys = [CANDIDATE, *(f"n{index}" for index in range(1, size))]
    graph = Graph()
    for key in keys:
        graph.node(key, NodeKind.PERSON, key)
    pairs = st.tuples(st.sampled_from(keys), st.sampled_from(keys))
    for source, target in draw(st.lists(pairs, max_size=20)):
        graph.link(source, target, draw(st.sampled_from([FIRM, CLAIMED, UNDECIDED])))
    return graph


@settings(max_examples=150, deadline=None)
@given(graph=graphs(), goal_index=st.integers(min_value=0, max_value=8))
def test_every_path_is_real_and_as_short_as_any(graph: Graph, goal_index: int) -> None:
    keys = sorted(graph.nodes)
    goal = keys[goal_index % len(keys)]
    distance = graph.distances(CANDIDATE)
    found = graph.paths(CANDIDATE, goal, limit=10)
    reachable = goal != CANDIDATE and distance.get(goal, MAX_PATH_LENGTH + 1) <= MAX_PATH_LENGTH
    assert bool(found) == reachable
    for path in found:
        assert path.keys[0] == CANDIDATE
        assert path.keys[-1] == goal
        assert len(path.steps) == distance[goal]
        for step in path.steps:
            assert {step.start, step.end} == {step.edge.source, step.edge.target}
            assert graph.edge(step.edge.source, step.edge.target) is step.edge
        assert len(set(path.keys)) == len(path.keys)  # shortest paths never loop
    assert [path.weak_steps for path in found] == sorted(path.weak_steps for path in found)


@settings(max_examples=100, deadline=None)
@given(graph=graphs())
def test_every_node_is_placed_inside_the_frame(graph: Graph) -> None:
    places = radial_layout(graph)
    assert set(places) == set(graph.nodes)
    for x, y in places.values():
        assert math.hypot(x, y) <= 1.0 + 1e-9
