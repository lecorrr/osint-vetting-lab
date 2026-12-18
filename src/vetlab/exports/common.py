"""What every export says about a node and an edge, so the three formats agree."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from xml.etree import ElementTree as ET

from vetlab.core.graph import CANDIDATE, Edge, Flag, Graph, Link, Node, NodeKind, radial_layout

# Characters XML 1.0 cannot carry at all, not even escaped. Register data is outside input,
# and one stray control character would make the whole file unreadable.
_NOT_XML = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


@dataclass(frozen=True)
class Header:
    reference: str  # the case
    screened_at: datetime | None
    exported_at: datetime
    creator: str  # the program and its version

    @property
    def description(self) -> str:
        when = f"{self.screened_at:%Y-%m-%d}" if self.screened_at else "no screening yet"
        return f"Connections in vetting case {self.reference}, from the screening of {when}"


@dataclass(frozen=True)
class NodeRow:
    id: str  # n0, n1, ...: graph keys hold spaces and colons, which some formats refuse
    key: str
    kind: NodeKind
    label: str
    identifier: str
    country: str
    flags: str
    risk: bool
    distance: int  # hops from the candidate; -1 when nothing connects them
    mentions: int
    details: str
    evidence: str  # behind its flags
    x: float  # the report's layout, in [-1, 1]
    y: float

    @property
    def candidate(self) -> bool:
        return self.key == CANDIDATE


@dataclass(frozen=True)
class EdgeRow:
    id: str
    source: str  # node row ids
    target: str
    label: str  # "founder, beneficial_owner 35%"
    relations: str
    basis: str
    status: str
    firm: bool
    share_percent: float | None
    since: str
    until: str
    links: str  # every link spelled out
    evidence: str


def node_rows(graph: Graph) -> list[NodeRow]:
    """Candidate first, then by distance, so ids read outwards from the candidate."""
    distance = graph.distances(CANDIDATE) if CANDIDATE in graph.nodes else {}
    places = radial_layout(graph)

    def order(node: Node) -> tuple[int, int, str, str]:
        hops = distance.get(node.key, len(graph.nodes))
        return (node.key != CANDIDATE, hops, node.kind.value, node.key)

    rows = []
    for index, node in enumerate(sorted(graph.nodes.values(), key=order)):
        x, y = places.get(node.key, (0.0, 0.0))
        rows.append(
            NodeRow(
                id=f"n{index}",
                key=node.key,
                kind=node.kind,
                label=clean(node.label),
                identifier=clean(node.identifier or ""),
                country=node.country or "",
                flags=", ".join(
                    sorted(flag.value for flag in node.flags if flag is not Flag.CANDIDATE)
                ),
                risk=bool(node.risks),
                distance=distance.get(node.key, -1),
                mentions=node.mentions,
                details=clean(
                    "; ".join(f"{name}={value}" for name, value in sorted(node.details.items()))
                ),
                evidence=", ".join(node.evidence),
                x=x,
                y=y,
            )
        )
    return rows


def edge_rows(graph: Graph, nodes: list[NodeRow]) -> list[EdgeRow]:
    ids = {row.key: row.id for row in nodes}
    return [_edge_row(f"e{index}", edge, ids) for index, edge in enumerate(graph.edges)]


def _edge_row(edge_id: str, edge: Edge, ids: dict[str, str]) -> EdgeRow:
    relations = _unique(link.relation.value for link in edge.links)
    shares = [link.share_percent for link in edge.links if link.share_percent is not None]
    starts = sorted(link.start for link in edge.links if link.start)
    ends = sorted(link.end for link in edge.links if link.end)
    share = max(shares) if shares else None
    label = ", ".join(relations) + (f" {share:g}%" if share is not None else "")
    return EdgeRow(
        id=edge_id,
        source=ids[edge.source],
        target=ids[edge.target],
        label=label,
        relations=", ".join(relations),
        basis=", ".join(_unique(link.basis.value for link in edge.links)),
        status=", ".join(_unique(link.status.value for link in edge.links)),
        firm=edge.firm,
        share_percent=share,
        since=starts[0] if starts else "",
        until=ends[-1] if ends and len(ends) == len(edge.links) else "",
        links=clean("; ".join(_spelled(link) for link in edge.links)),
        evidence=", ".join(_unique(item for link in edge.links for item in link.evidence)),
    )


def _spelled(link: Link) -> str:
    """founder (register, confirmed, 35%, 2019-10-08..2021-01-01)"""
    parts = [link.basis.value, link.status.value]
    if link.share_percent is not None:
        parts.append(f"{link.share_percent:g}%")
    if link.start or link.end:
        parts.append(f"{link.start or ''}..{link.end or ''}")
    return f"{link.relation.value} ({', '.join(parts)})"


def _unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(values))


def clean(text: str) -> str:
    return _NOT_XML.sub("\ufffd", text)


def serialise(root: ET.Element) -> bytes:
    ET.indent(root)
    data: bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return data
