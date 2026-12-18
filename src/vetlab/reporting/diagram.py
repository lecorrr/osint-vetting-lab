"""The connections diagram, drawn as inline SVG for the report.

Every name in it comes from a register or a court record, so every piece of text is
escaped before it becomes markup; numbers are formatted here, never passed through.
"""

import math

from markupsafe import Markup, escape

from vetlab.reporting import i18n
from vetlab.reporting.model import Connections, DiagramEdge, DiagramNode

WIDTH = 640.0
HEIGHT = 400.0
_SIDE_ROOM = 120.0  # for labels left and right of the outermost ring
_TOP_ROOM = 24.0
_LABEL_CHARS = 34
_COLOURS = {"person": "#1f5fa8", "organisation": "#0f766e", "court_case": "#6b21a8"}
_CANDIDATE = "#1b1b1b"
_RISK = "#b3261e"


def connections_svg(connections: Connections, language: str) -> Markup:
    places = {node.key: _place(node) for node in connections.nodes}
    title = escape(i18n.text("diagram_title", language))
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH:.0f} {HEIGHT:.0f}" '
        f'width="100%" role="img" aria-label="{title}" class="connections">'
    ]
    parts += [_edge(edge, places) for edge in connections.edges]
    parts += [_edge_label(edge, places, language) for edge in connections.edges]
    parts += [_node(node, places[node.key]) for node in connections.nodes]
    parts += [_node_label(node, places[node.key]) for node in connections.nodes]
    parts.append("</svg>")
    return Markup("".join(parts))  # noqa: S704 - every text and attribute value is escaped


def _place(node: DiagramNode) -> tuple[float, float]:
    x = WIDTH / 2 + node.x * (WIDTH / 2 - _SIDE_ROOM)
    y = HEIGHT / 2 + node.y * (HEIGHT / 2 - _TOP_ROOM)
    return x, y


def _edge(edge: DiagramEdge, places: dict[str, tuple[float, float]]) -> str:
    (x1, y1), (x2, y2) = places[edge.source], places[edge.target]
    style = (
        'stroke="#5f6368" stroke-width="1.2"'
        if edge.firm
        else 'stroke="#9aa0a6" stroke-width="1" stroke-dasharray="4 3"'
    )
    return f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" {style}/>'


def _edge_label(edge: DiagramEdge, places: dict[str, tuple[float, float]], language: str) -> str:
    """Written nearer the outer end of the line, away from the crowded middle."""
    inner, outer = places[edge.source], places[edge.target]
    if _from_middle(inner) > _from_middle(outer):
        inner, outer = outer, inner
    x = inner[0] + 0.62 * (outer[0] - inner[0])
    y = inner[1] + 0.62 * (outer[1] - inner[1])
    words = ", ".join(
        i18n.from_table(i18n.ROLES, relation, language) for relation in edge.relations
    )
    if edge.share_percent is not None:
        words += f" {edge.share_percent:g}%"
    return (
        f'<text x="{x:.1f}" y="{y - 2:.1f}" font-size="6.5" fill="#5f6368" '
        f'text-anchor="middle">{escape(_short(words, _LABEL_CHARS))}</text>'
    )


def _from_middle(place: tuple[float, float]) -> float:
    return math.hypot(place[0] - WIDTH / 2, place[1] - HEIGHT / 2)


def _node(node: DiagramNode, place: tuple[float, float]) -> str:
    x, y = place
    colour = _CANDIDATE if node.candidate else _RISK if node.risks else _COLOURS[node.kind]
    size = 9.0 if node.candidate else 7.0 if node.risks else 5.5
    paint = f'fill="{colour}" stroke="#ffffff" stroke-width="1.2"'
    if node.kind == "organisation":
        return (
            f'<rect x="{x - size:.1f}" y="{y - size:.1f}" width="{2 * size:.1f}" '
            f'height="{2 * size:.1f}" rx="1.5" {paint}/>'
        )
    if node.kind == "court_case":
        points = f"{x:.1f},{y - size - 1:.1f} {x + size + 1:.1f},{y:.1f} "
        points += f"{x:.1f},{y + size + 1:.1f} {x - size - 1:.1f},{y:.1f}"
        return f'<polygon points="{points}" {paint}/>'
    return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{size:.1f}" {paint}/>'


def _node_label(node: DiagramNode, place: tuple[float, float]) -> str:
    """Labels point away from the middle, so they run outwards rather than across lines."""
    x, y = place
    if node.candidate or abs(node.x) < 0.2:
        anchor, dx, dy = "middle", 0.0, 17.0 if node.y >= 0 or node.candidate else -11.0
    elif node.x > 0:
        anchor, dx, dy = "start", 11.0, 3.0
    else:
        anchor, dx, dy = "end", -11.0, 3.0
    weight = ' font-weight="bold"' if node.candidate or node.risks else ""
    colour = _RISK if node.risks else "#1b1b1b"
    return (
        f'<text x="{x + dx:.1f}" y="{y + dy:.1f}" font-size="7.5" fill="{colour}" '
        f'text-anchor="{anchor}"{weight}>{escape(_short(node.label, _LABEL_CHARS))}</text>'
    )


def _short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
