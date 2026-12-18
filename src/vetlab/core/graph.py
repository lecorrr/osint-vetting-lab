"""A case's connections as a graph: who and what the candidate is linked to, how, on what
basis, and the shortest ways from the candidate to anything that carries a risk.

Nodes are people, organisations and court cases. An edge joins two nodes and carries every
link found between them, each with its basis (a register, the candidate's own claim, a
court record), its status (confirmed, waiting for the analyst, unverified, contradicted)
and the evidence it rests on. A path is only as good as its weakest link, so paths that
rest on a claim or an undecided match say so.
"""

import math
from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum

CANDIDATE = "candidate"  # the key of the person being vetted
MAX_PATH_LENGTH = 4
_MAX_PATHS_SEEN = 64  # enough to pick the best few; a dense graph has far more


class NodeKind(StrEnum):
    PERSON = "person"
    ORGANISATION = "organisation"
    COURT_CASE = "court_case"


class Flag(StrEnum):
    CANDIDATE = "candidate"
    SANCTIONED = "sanctioned"
    PEP = "pep"
    HOSTILE_STATE = "hostile_state"
    LITIGATION = "litigation"


RISK_FLAGS = (Flag.SANCTIONED, Flag.PEP, Flag.HOSTILE_STATE, Flag.LITIGATION)


class Relation(StrEnum):
    """How a person or organisation is tied to an organisation or a court case."""

    FOUNDER = "founder"
    BENEFICIAL_OWNER = "beneficial_owner"
    DIRECTOR = "director"  # a head, board member or director on a register, or as claimed
    SIGNATORY = "signatory"  # may sign for the company without running it
    SECRETARY = "secretary"
    OFFICER = "officer"  # any other officer role a register lists
    EMPLOYEE = "employee"  # only ever claimed: registers do not list staff
    PARTY = "party"  # to a court case


OWNERSHIP = frozenset({Relation.FOUNDER, Relation.BENEFICIAL_OWNER})


class Basis(StrEnum):
    REGISTER = "register"  # a company register's record
    CLAIM = "claim"  # what the candidate stated
    COURT = "court"  # a court record


class LinkStatus(StrEnum):
    CONFIRMED = "confirmed"  # the record is confirmed, or the claim agrees with a register
    UNCONFIRMED = "unconfirmed"  # it hangs off a match the analyst has not decided yet
    UNVERIFIED = "unverified"  # a claim no register could check
    CONTRADICTED = "contradicted"  # a claim a register contradicts


@dataclass(frozen=True)
class Link:
    relation: Relation
    basis: Basis
    status: LinkStatus
    share_percent: float | None = None
    start: str | None = None  # ISO dates, as the source gives them
    end: str | None = None
    evidence: tuple[str, ...] = ()  # evidence ids

    @property
    def firm(self) -> bool:
        """A record, not a claim, and one the analyst has not left undecided."""
        return self.basis is not Basis.CLAIM and self.status is LinkStatus.CONFIRMED


@dataclass
class Node:
    key: str
    kind: NodeKind
    label: str
    identifier: str | None = None
    country: str | None = None
    flags: set[Flag] = field(default_factory=set)
    details: dict[str, str] = field(default_factory=dict)
    mentions: int = 0  # relevant monitoring hits that name it
    evidence: list[str] = field(default_factory=list)  # for its flags: a listing, say

    @property
    def risks(self) -> list[Flag]:
        return [flag for flag in RISK_FLAGS if flag in self.flags]


@dataclass
class Edge:
    source: str
    target: str
    links: list[Link] = field(default_factory=list)

    @property
    def firm(self) -> bool:
        return any(link.firm for link in self.links)

    def other(self, key: str) -> str:
        return self.target if key == self.source else self.source


@dataclass(frozen=True)
class Step:
    edge: Edge
    start: str
    end: str

    @property
    def forward(self) -> bool:
        return self.edge.source == self.start


@dataclass(frozen=True)
class Path:
    steps: tuple[Step, ...]

    @property
    def keys(self) -> tuple[str, ...]:
        if not self.steps:
            return ()
        return (self.steps[0].start, *(step.end for step in self.steps))

    @property
    def firm(self) -> bool:
        return all(step.edge.firm for step in self.steps)

    @property
    def weak_steps(self) -> int:
        return sum(not step.edge.firm for step in self.steps)


class Graph:
    def __init__(self) -> None:
        self.nodes: dict[str, Node] = {}
        self._edges: dict[tuple[str, str], Edge] = {}

    def node(
        self,
        key: str,
        kind: NodeKind,
        label: str,
        *,
        identifier: str | None = None,
        country: str | None = None,
        flags: Iterable[Flag] = (),
        details: Mapping[str, str] | None = None,
    ) -> Node:
        """The node with this key, created or completed: what a later source knows is added
        to what an earlier one said, never overwritten."""
        node = self.nodes.get(key)
        if node is None:
            node = Node(key, kind, label, identifier, country)
            self.nodes[key] = node
        node.identifier = node.identifier or identifier
        node.country = node.country or country
        node.flags.update(flags)
        for name, value in (details or {}).items():
            node.details.setdefault(name, value)
        return node

    def link(self, source: str, target: str, link: Link) -> None:
        if source == target:
            return
        if source not in self.nodes or target not in self.nodes:
            raise KeyError(f"link between unknown nodes {source!r} and {target!r}")
        edge = self._edges.get((source, target))
        if edge is None:
            edge = Edge(source, target)
            self._edges[(source, target)] = edge
        bare = replace(link, evidence=())
        for index, known in enumerate(edge.links):
            if replace(known, evidence=()) == bare:  # one fact from two documents cites both
                evidence = tuple(dict.fromkeys((*known.evidence, *link.evidence)))
                edge.links[index] = replace(known, evidence=evidence)
                return
        edge.links.append(link)

    @property
    def edges(self) -> list[Edge]:
        return [self._edges[key] for key in sorted(self._edges)]

    def edge(self, source: str, target: str) -> Edge | None:
        return self._edges.get((source, target))

    def flag_countries(self, countries: frozenset[str], flag: Flag) -> None:
        for node in self.nodes.values():
            if node.country in countries:
                node.flags.add(flag)

    def neighbours(self) -> dict[str, list[Edge]]:
        around: dict[str, list[Edge]] = {key: [] for key in self.nodes}
        for edge in self.edges:
            around[edge.source].append(edge)
            around[edge.target].append(edge)
        return around

    def distances(self, start: str) -> dict[str, int]:
        """Hops from `start` to every node it reaches, links followed either way."""
        around = self.neighbours()
        seen = {start: 0}
        queue = deque([start])
        while queue:
            key = queue.popleft()
            for edge in around.get(key, []):
                other = edge.other(key)
                if other not in seen:
                    seen[other] = seen[key] + 1
                    queue.append(other)
        return seen

    def paths(
        self, start: str, goal: str, max_length: int = MAX_PATH_LENGTH, limit: int = 5
    ) -> list[Path]:
        """The shortest paths between two nodes, firm ones first, at most `limit` of them."""
        if start not in self.nodes or goal not in self.nodes or start == goal:
            return []
        distance = self.distances(start)
        if distance.get(goal, max_length + 1) > max_length:
            return []
        around = self.neighbours()
        found: list[Path] = []

        def back(key: str, tail: tuple[Step, ...]) -> None:
            if key == start:
                found.append(Path(tail))
                return
            for edge in around[key]:
                if len(found) >= _MAX_PATHS_SEEN:
                    return
                previous = edge.other(key)
                if distance.get(previous) == distance[key] - 1:
                    back(previous, (Step(edge, previous, key), *tail))

        back(goal, ())
        found.sort(key=lambda path: (path.weak_steps, path.keys))
        return found[:limit]

    def risk_paths(self, start: str = CANDIDATE, max_length: int = MAX_PATH_LENGTH) -> list[Path]:
        """The best path to each node that carries a risk, nearest first."""
        reached = self.distances(start)
        flagged = [
            key
            for key, node in self.nodes.items()
            if key != start and node.risks and reached.get(key, max_length + 1) <= max_length
        ]
        best = [found[0] for key in flagged if (found := self.paths(start, key, max_length, 1))]
        return sorted(best, key=lambda path: (len(path.steps), path.weak_steps, path.keys))


def radial_layout(graph: Graph, root: str = CANDIDATE) -> dict[str, tuple[float, float]]:
    """Positions in [-1, 1] on both axes: the root in the middle, each ring one hop further
    out, and every node in the wedge of the node it was reached from, so branches do not
    cross. Nodes the root does not reach go on an outer ring."""
    if root not in graph.nodes:
        return {}
    children, depth = _tree(graph, root)
    rings = max(depth.values()) or 1
    unreached = sorted(key for key in graph.nodes if key not in depth)
    if unreached:
        rings += 1
    weight = _leaves(children, root)
    places: dict[str, tuple[float, float]] = {root: (0.0, 0.0)}

    def spread(key: str, start: float, width: float) -> None:
        total = sum(weight[child] for child in children[key]) or 1
        at = start
        for child in children[key]:
            share = width * weight[child] / total
            angle = at + share / 2
            radius = depth[child] / rings
            places[child] = (radius * math.cos(angle), radius * math.sin(angle))
            spread(child, at, share)
            at += share

    spread(root, -math.pi / 2, 2 * math.pi)
    for index, key in enumerate(unreached):
        angle = -math.pi / 2 + 2 * math.pi * (index + 0.5) / len(unreached)
        places[key] = (math.cos(angle), math.sin(angle))
    return places


def _tree(graph: Graph, root: str) -> tuple[dict[str, list[str]], dict[str, int]]:
    """A breadth-first tree: each node hangs off the first node it was reached from, with
    neighbours visited in key order, so the layout is the same on every run."""
    around = graph.neighbours()
    depth = {root: 0}
    children: dict[str, list[str]] = {key: [] for key in graph.nodes}
    queue = deque([root])
    while queue:
        key = queue.popleft()
        for other in sorted({edge.other(key) for edge in around[key]}):
            if other not in depth:
                depth[other] = depth[key] + 1
                children[key].append(other)
                queue.append(other)
    return children, depth


def _leaves(children: Mapping[str, list[str]], root: str) -> dict[str, int]:
    weight: dict[str, int] = {}

    def count(key: str) -> int:
        weight[key] = sum(count(child) for child in children[key]) or 1
        return weight[key]

    count(root)
    return weight
