"""GEXF 1.3 for Gephi: the graph with its attributes, and the report's layout and colours
through the viz module, so the file opens looking like the report's diagram."""

from xml.etree import ElementTree as ET

from vetlab.core.graph import Graph, NodeKind
from vetlab.exports.common import EdgeRow, Header, NodeRow, edge_rows, node_rows, serialise

NAMESPACE = "http://gexf.net/1.3"
VIZ = "http://gexf.net/1.3/viz"
SCALE = 500.0  # layout units to Gephi's; Gephi's y axis points up, the report's down

_NODE_ATTRIBUTES = (
    ("key", "string"),
    ("kind", "string"),
    ("identifier", "string"),
    ("country", "string"),
    ("flags", "string"),
    ("risk", "boolean"),
    ("distance", "integer"),
    ("mentions", "integer"),
    ("details", "string"),
    ("evidence", "string"),
)
_EDGE_ATTRIBUTES = (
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
_COLOURS = {
    NodeKind.PERSON: (31, 95, 168),
    NodeKind.ORGANISATION: (15, 118, 110),
    NodeKind.COURT_CASE: (107, 33, 168),
}
CANDIDATE_COLOUR = (27, 27, 27)
RISK_COLOUR = (179, 38, 30)


def to_gexf(graph: Graph, header: Header) -> bytes:
    # The namespaces are written as attributes and the viz prefix into the names, rather
    # than through ElementTree's registry, which is global and shared between threads.
    root = ET.Element("gexf", {"xmlns": NAMESPACE, "xmlns:viz": VIZ, "version": "1.3"})
    meta = ET.SubElement(root, _tag("meta"), {"lastmodifieddate": f"{header.exported_at:%Y-%m-%d}"})
    ET.SubElement(meta, _tag("creator")).text = header.creator
    ET.SubElement(meta, _tag("description")).text = header.description
    body = ET.SubElement(root, _tag("graph"), {"mode": "static", "defaultedgetype": "directed"})
    _declare(body, "node", _NODE_ATTRIBUTES)
    _declare(body, "edge", _EDGE_ATTRIBUTES)
    nodes = node_rows(graph)
    node_list = ET.SubElement(body, _tag("nodes"))
    for row in nodes:
        _node(node_list, row)
    edge_list = ET.SubElement(body, _tag("edges"))
    for edge in edge_rows(graph, nodes):
        _edge(edge_list, edge)
    return serialise(root)


def _declare(graph: ET.Element, kind: str, attributes: tuple[tuple[str, str], ...]) -> None:
    declared = ET.SubElement(graph, _tag("attributes"), {"class": kind, "mode": "static"})
    for name, kind_of_value in attributes:
        ET.SubElement(
            declared, _tag("attribute"), {"id": name, "title": name, "type": kind_of_value}
        )


def _node(parent: ET.Element, row: NodeRow) -> None:
    node = ET.SubElement(parent, _tag("node"), {"id": row.id, "label": row.label})
    _values(
        node,
        {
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
    red, green, blue = _colour(row)
    colour = {"r": str(red), "g": str(green), "b": str(blue), "a": "1.0"}
    ET.SubElement(node, _viz("color"), colour)
    position = {"x": _number(row.x * SCALE), "y": _number(-row.y * SCALE), "z": "0.0"}
    ET.SubElement(node, _viz("position"), position)
    size = 16.0 if row.candidate else 12.0 if row.risk else 9.0
    ET.SubElement(node, _viz("size"), {"value": f"{size:.1f}"})


def _edge(parent: ET.Element, row: EdgeRow) -> None:
    attributes = {"id": row.id, "source": row.source, "target": row.target, "label": row.label}
    edge = ET.SubElement(parent, _tag("edge"), attributes)
    _values(
        edge,
        {
            "relations": row.relations,
            "basis": row.basis,
            "status": row.status,
            "firm": _boolean(row.firm),
            "share_percent": "" if row.share_percent is None else f"{row.share_percent:g}",
            "since": row.since,
            "until": row.until,
            "links": row.links,
            "evidence": row.evidence,
        },
    )
    grey = (95, 99, 104) if row.firm else (154, 160, 166)
    colour = {"r": str(grey[0]), "g": str(grey[1]), "b": str(grey[2]), "a": "1.0"}
    ET.SubElement(edge, _viz("color"), colour)
    ET.SubElement(edge, _viz("thickness"), {"value": "2.0" if row.firm else "1.0"})
    ET.SubElement(edge, _viz("shape"), {"value": "solid" if row.firm else "dashed"})


def _values(element: ET.Element, values: dict[str, str]) -> None:
    """Empty values are left out: GEXF then reads them as missing, not as an empty string."""
    present = {name: value for name, value in values.items() if value != ""}
    if present:
        holder = ET.SubElement(element, _tag("attvalues"))
        for name, value in present.items():
            ET.SubElement(holder, _tag("attvalue"), {"for": name, "value": value})


def _colour(row: NodeRow) -> tuple[int, int, int]:
    if row.candidate:
        return CANDIDATE_COLOUR
    return RISK_COLOUR if row.risk else _COLOURS[row.kind]


def _number(value: float) -> str:
    return f"{value + 0.0:.2f}"  # + 0.0 turns -0.0 into 0.0


def _boolean(value: bool) -> str:
    return "true" if value else "false"


def _tag(name: str) -> str:
    return name


def _viz(name: str) -> str:
    return f"viz:{name}"
