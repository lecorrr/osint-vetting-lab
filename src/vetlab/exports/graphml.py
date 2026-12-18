"""GraphML, the plain graph format most tools read (yEd, Cytoscape, NetworkX, Neo4j)."""

from xml.etree import ElementTree as ET

from vetlab.core.graph import Graph
from vetlab.exports.common import Header, edge_rows, node_rows, serialise

NAMESPACE = "http://graphml.graphdrawing.org/xmlns"

_NODE_KEYS = (
    ("label", "string"),
    ("key", "string"),
    ("kind", "string"),
    ("identifier", "string"),
    ("country", "string"),
    ("flags", "string"),
    ("risk", "boolean"),
    ("distance", "int"),
    ("mentions", "int"),
    ("details", "string"),
    ("evidence", "string"),
)
_EDGE_KEYS = (
    ("label", "string"),
    ("relations", "string"),
    ("basis", "string"),
    ("status", "string"),
    ("firm", "boolean"),
    ("share_percent", "double"),
    ("since", "string"),
    ("until", "string"),
    ("links", "string"),
    ("evidence", "string"),
)


def to_graphml(graph: Graph, header: Header) -> bytes:
    root = ET.Element("graphml", {"xmlns": NAMESPACE})
    for kind, keys in (("node", _NODE_KEYS), ("edge", _EDGE_KEYS)):
        for name, type_name in keys:
            attributes = {"id": f"{kind}_{name}", "for": kind}
            attributes |= {"attr.name": name, "attr.type": type_name}
            ET.SubElement(root, "key", attributes)
    body = ET.SubElement(root, "graph", {"id": "connections", "edgedefault": "directed"})
    ET.SubElement(body, "desc").text = header.description
    nodes = node_rows(graph)
    for row in nodes:
        node = ET.SubElement(body, "node", {"id": row.id})
        _data(
            node,
            "node",
            {
                "label": row.label,
                "key": row.key,
                "kind": row.kind.value,
                "identifier": row.identifier,
                "country": row.country,
                "flags": row.flags,
                "risk": _boolean(row.risk),
                "distance": str(row.distance),
                "mentions": str(row.mentions),
                "details": row.details,
                "evidence": row.evidence,
            },
        )
    for link in edge_rows(graph, nodes):
        edge = ET.SubElement(
            body, "edge", {"id": link.id, "source": link.source, "target": link.target}
        )
        _data(
            edge,
            "edge",
            {
                "label": link.label,
                "relations": link.relations,
                "basis": link.basis,
                "status": link.status,
                "firm": _boolean(link.firm),
                "share_percent": "" if link.share_percent is None else f"{link.share_percent:g}",
                "since": link.since,
                "until": link.until,
                "links": link.links,
                "evidence": link.evidence,
            },
        )
    return serialise(root)


def _data(element: ET.Element, kind: str, values: dict[str, str]) -> None:
    for name, value in values.items():
        if value != "":
            ET.SubElement(element, "data", {"key": f"{kind}_{name}"}).text = value


def _boolean(value: bool) -> str:
    return "true" if value else "false"
