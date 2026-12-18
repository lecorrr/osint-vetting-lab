"""The report's connections section: the diagram and the paths to risks."""

import dataclasses

from defusedxml import ElementTree as ET

from tests.unit.test_reporting import report
from vetlab.reporting.diagram import connections_svg
from vetlab.reporting.model import Connections, DiagramEdge, DiagramNode, PathStep, RiskPath
from vetlab.reporting.render import render_html, render_pdf

SVG = "{http://www.w3.org/2000/svg}"


def connections(paths: bool = True) -> Connections:
    nodes = [
        DiagramNode("candidate", "person", "Тарас Остапчук", True, [], 0.0, 0.0),
        DiagramNode("UA-EDR:1", "organisation", "ТОВ «БОРЕЙ ТЕХПОСТАЧ»", False, [], 0.5, 0.0),
        DiagramNode(
            "org:sk",
            "organisation",
            "АКЦІОНЕРНЕ ТОВАРИСТВО «СЄВЄРНИЙ КОНТУР» (РОСІЙСЬКА ФЕДЕРАЦІЯ)",
            False,
            ["sanctioned", "hostile_state"],
            1.0,
            0.0,
        ),
        DiagramNode("person:x", "person", "<script>alert(1)</script>", False, [], -0.5, 0.5),
        DiagramNode("court:1", "court_case", "Brightline v. Savchyn", False, ["litigation"], 0, -1),
    ]
    edges = [
        DiagramEdge("candidate", "UA-EDR:1", True, ["founder", "beneficial_owner"], 35.0),
        DiagramEdge("org:sk", "UA-EDR:1", True, ["founder"], None),
        DiagramEdge("person:x", "candidate", False, ["employee"], None),
        DiagramEdge("candidate", "court:1", True, ["party"], None),
    ]
    found = [
        RiskPath(
            [
                PathStep(["founder", "beneficial_owner"], True, True, ["E2"], "ТОВ «БОРЕЙ»", []),
                PathStep(["founder"], False, True, ["E2", "E10"], "АТ «СК»", ["sanctioned"]),
            ],
            True,
        )
    ]
    return Connections("Тарас Остапчук", nodes, edges, found if paths else [])


def test_the_diagram_is_well_formed_svg_with_a_shape_per_kind() -> None:
    svg = ET.fromstring(str(connections_svg(connections(), "en")))
    assert svg.tag == f"{SVG}svg"
    assert svg.get("aria-label") == "Diagram of the candidate's connections"
    assert len(svg.findall(f"{SVG}circle")) == 2  # people
    assert len(svg.findall(f"{SVG}rect")) == 2  # organisations
    assert len(svg.findall(f"{SVG}polygon")) == 1  # the court case
    lines = svg.findall(f"{SVG}line")
    assert [line.get("stroke-dasharray") for line in lines] == [None, None, "4 3", None]


def test_names_in_the_diagram_stay_text() -> None:
    markup = str(connections_svg(connections(), "en"))
    assert "<script>" not in markup
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in markup


def test_long_names_are_shortened_and_relations_translated() -> None:
    texts = [
        text.text
        for text in ET.fromstring(str(connections_svg(connections(), "uk"))).iter(f"{SVG}text")
    ]
    assert "АКЦІОНЕРНЕ ТОВАРИСТВО «СЄВЄРНИЙ К…" in texts
    assert "засновник, кінцевий бенефіціарний…" in texts
    assert "сторона справи" in texts


def test_the_report_lists_paths_with_arrows_risks_and_evidence() -> None:
    html = render_html(dataclasses.replace(report(), connections=connections()), "en")
    assert "<h2>Connections</h2>" in html
    assert "<svg" in html
    assert (
        "Тарас Остапчук → (founder, beneficial owner) ТОВ «БОРЕЙ» ← (founder) АТ «СК» "
        '<span class="warn">[sanctioned]</span>'
    ) in html
    assert "<td>E2, E10</td>" in html  # in the order of the evidence list
    assert "register and court records" in html


def test_a_report_without_risky_connections_says_so() -> None:
    quiet = dataclasses.replace(report(), connections=connections(paths=False))
    assert "Серед зв&#39;язків немає санкцій" in render_html(quiet, "uk")
    assert "Connections" not in render_html(report(), "en")


def test_the_diagram_renders_into_the_pdf() -> None:
    html = render_html(dataclasses.replace(report(), connections=connections()), "en")
    assert render_pdf(html).startswith(b"%PDF-")
