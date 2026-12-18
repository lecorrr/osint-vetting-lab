"""The files for Gephi and Maltego: valid against the format, complete, and inert."""

import csv
import io
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
from defusedxml import ElementTree as ET
from lxml import etree

from vetlab.core.graph import (
    CANDIDATE,
    Basis,
    Flag,
    Graph,
    Link,
    LinkStatus,
    NodeKind,
    Relation,
)
from vetlab.exports import FORMATS, Header
from vetlab.exports.gexf import to_gexf
from vetlab.exports.graphml import to_graphml
from vetlab.exports.maltego import to_maltego

SCHEMA = Path(__file__).parents[1] / "schemas" / "gexf-1.3" / "gexf.rng"
GEXF = "{http://gexf.net/1.3}"
VIZ = "{http://gexf.net/1.3/viz}"
GRAPHML = "{http://graphml.graphdrawing.org/xmlns}"
HEADER = Header(
    "VET-2026-58F334",
    datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
    datetime(2026, 12, 18, 9, 30, tzinfo=UTC),
    "osint-vetting-lab test",
)


def sample() -> Graph:
    graph = Graph()
    graph.node(CANDIDATE, NodeKind.PERSON, "Тарас Остапчук", country="UA", flags=[Flag.CANDIDATE])
    graph.node(
        "UA-EDR:41273918",
        NodeKind.ORGANISATION,
        "ТОВ «БОРЕЙ ТЕХПОСТАЧ»",
        identifier="UA-EDR:41273918",
        country="UA",
        details={"registered": "2019-10-08"},
    )
    graph.node(
        "org:severni kontur",
        NodeKind.ORGANISATION,
        "АТ «СЄВЄРНИЙ КОНТУР» (РОСІЙСЬКА ФЕДЕРАЦІЯ)",
        country="RU",
        flags=[Flag.SANCTIONED, Flag.HOSTILE_STATE],
    ).evidence.append("00000000-0000-0000-0000-000000000003")
    graph.node("person:odd", NodeKind.PERSON, '=HYPERLINK("http://x")\x00 & <b>Kim</b>')
    graph.node("court:9100412", NodeKind.COURT_CASE, "Brightline Ledger Inc. v. Savchyn")
    graph.node("person:far", NodeKind.PERSON, "Nobody Connected")
    evidence = ("00000000-0000-0000-0000-000000000001",)
    graph.link(
        CANDIDATE,
        "UA-EDR:41273918",
        Link(Relation.FOUNDER, Basis.REGISTER, LinkStatus.CONFIRMED, evidence=evidence),
    )
    graph.link(
        CANDIDATE,
        "UA-EDR:41273918",
        Link(
            Relation.BENEFICIAL_OWNER,
            Basis.REGISTER,
            LinkStatus.CONFIRMED,
            share_percent=35.0,
            evidence=evidence,
        ),
    )
    graph.link(
        "org:severni kontur",
        "UA-EDR:41273918",
        Link(Relation.FOUNDER, Basis.REGISTER, LinkStatus.CONFIRMED, evidence=evidence),
    )
    graph.link(
        "person:odd",
        "UA-EDR:41273918",
        Link(Relation.DIRECTOR, Basis.REGISTER, LinkStatus.UNCONFIRMED, start="2020-01-01"),
    )
    graph.link(
        CANDIDATE,
        "court:9100412",
        Link(Relation.PARTY, Basis.COURT, LinkStatus.CONFIRMED, start="2018-03-09"),
    )
    return graph


def test_gexf_is_valid_against_the_published_schema() -> None:
    schema = etree.RelaxNG(etree.parse(str(SCHEMA)))
    for graph in (sample(), Graph()):
        document = etree.fromstring(to_gexf(graph, HEADER))
        assert schema.validate(document), schema.error_log


def test_gexf_holds_every_node_and_edge_with_declared_attributes() -> None:
    root = ET.fromstring(to_gexf(sample(), HEADER))
    assert root.get("version") == "1.3"
    assert root.findtext(f"{GEXF}meta/{GEXF}description") == (
        "Connections in vetting case VET-2026-58F334, from the screening of 2026-12-01"
    )
    declared = {
        (group.get("class"), attribute.get("id"))
        for group in root.iter(f"{GEXF}attributes")
        for attribute in group
    }
    nodes = root.findall(f".//{GEXF}node")
    edges = root.findall(f".//{GEXF}edge")
    assert len(nodes) == 6
    assert len(edges) == 4
    assert nodes[0].get("label") == "Тарас Остапчук"  # the candidate comes first
    for element, kind in [(node, "node") for node in nodes] + [(edge, "edge") for edge in edges]:
        for value in element.iter(f"{GEXF}attvalue"):
            assert (kind, value.get("for")) in declared
    ids = {node.get("id") for node in nodes}
    assert len(ids) == len(nodes)
    assert all(edge.get("source") in ids and edge.get("target") in ids for edge in edges)
    stake = next(edge for edge in edges if edge.get("label") == "founder, beneficial_owner 35%")
    values = {item.get("for"): item.get("value") for item in stake.iter(f"{GEXF}attvalue")}
    assert values["firm"] == "true"
    assert values["share_percent"] == "35"
    assert stake.find(f"{VIZ}shape").get("value") == "solid"  # type: ignore[union-attr]


def test_gexf_colours_risks_red_and_dashes_weak_links() -> None:
    root = ET.fromstring(to_gexf(sample(), HEADER))
    colours = {
        node.get("label"): tuple(int(node.find(f"{VIZ}color").get(c)) for c in "rgb")  # type: ignore[union-attr, arg-type]
        for node in root.iter(f"{GEXF}node")
    }
    assert colours["АТ «СЄВЄРНИЙ КОНТУР» (РОСІЙСЬКА ФЕДЕРАЦІЯ)"] == (179, 38, 30)
    assert colours["Тарас Остапчук"] == (27, 27, 27)
    weak = [
        edge
        for edge in root.iter(f"{GEXF}edge")
        if edge.find(f"{VIZ}shape").get("value") == "dashed"  # type: ignore[union-attr]
    ]
    assert [edge.get("label") for edge in weak] == ["director"]


def test_text_xml_cannot_carry_is_replaced_and_markup_stays_text() -> None:
    cleaned = '=HYPERLINK("http://x")\ufffd & <b>Kim</b>'
    gexf = to_gexf(sample(), HEADER)
    assert b"\x00" not in gexf
    assert cleaned in [node.get("label") for node in ET.fromstring(gexf).iter(f"{GEXF}node")]
    graphml = to_graphml(sample(), HEADER)
    assert b"\x00" not in graphml
    labels = ET.fromstring(graphml).iter(f"{GRAPHML}data")
    assert cleaned in [data.text for data in labels if data.get("key") == "node_label"]


def test_graphml_declares_every_key_it_uses() -> None:
    root = ET.fromstring(to_graphml(sample(), HEADER))
    keys = {key.get("id"): key.get("for") for key in root.findall(f"{GRAPHML}key")}
    graph = root.find(f"{GRAPHML}graph")
    assert graph is not None
    assert graph.get("edgedefault") == "directed"
    for element in graph:
        for data in element.findall(f"{GRAPHML}data"):
            assert keys[data.get("key")] == element.tag.removeprefix(GRAPHML)
    nodes = graph.findall(f"{GRAPHML}node")
    ids = {node.get("id") for node in nodes}
    edges = graph.findall(f"{GRAPHML}edge")
    assert len(nodes) == 6
    assert all(edge.get("source") in ids and edge.get("target") in ids for edge in edges)
    distances = [node.findtext(f"{GRAPHML}data[@key='node_distance']") for node in nodes]
    assert distances == ["0", "1", "1", "2", "2", "-1"]  # outwards; -1 is unconnected


def tables(data: bytes) -> dict[str, list[list[str]]]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.testzip() is None
        return {
            name: list(csv.reader(io.StringIO(archive.read(name).decode("utf-8-sig"))))
            for name in archive.namelist()
            if name.endswith(".csv")
        }


def test_maltego_gets_one_table_per_kind_of_link() -> None:
    found = tables(to_maltego(sample(), HEADER))
    assert sorted(found) == [
        "company-to-company.csv",
        "person-to-company.csv",
        "person-to-court-case.csv",
    ]
    heading, *rows = found["person-to-company.csv"]
    assert heading[:4] == ["maltego.Person", "maltego.Company", "label", "relations"]
    assert ["Тарас Остапчук", "ТОВ «БОРЕЙ ТЕХПОСТАЧ»", "founder, beneficial_owner 35%"] in [
        row[:3] for row in rows
    ]
    assert found["person-to-court-case.csv"][0][:2] == ["maltego.Person", "maltego.Phrase"]
    assert all(len(row) == len(heading) for table in found.values() for row in table)


def test_maltego_cells_never_start_a_formula() -> None:
    rows = tables(to_maltego(sample(), HEADER))["person-to-company.csv"]
    names = [row[0] for row in rows]
    assert '\'=HYPERLINK("http://x")\ufffd & <b>Kim</b>' in names
    assert not any(cell.startswith(("=", "+", "-", "@")) for row in rows for cell in row)


def test_maltego_files_carry_a_byte_order_mark_and_a_readme() -> None:
    with zipfile.ZipFile(io.BytesIO(to_maltego(sample(), HEADER))) as archive:
        assert archive.read("company-to-company.csv").startswith(b"\xef\xbb\xbf")
        readme = archive.read("README.txt").decode()
    assert "Import a 3rd Party Table" in readme
    assert "person-to-company.csv           2 links" in readme
    assert "company-to-company.csv          1 link\n" in readme
    assert "\u2014" not in readme


def test_an_empty_graph_still_exports() -> None:
    with zipfile.ZipFile(io.BytesIO(to_maltego(Graph(), HEADER))) as archive:
        assert archive.namelist() == ["README.txt"]
        assert "(no links)" in archive.read("README.txt").decode()
    unscreened = Header("VET-1", None, HEADER.exported_at, "test")
    assert "no screening yet" in unscreened.description


@pytest.mark.parametrize("name", sorted(FORMATS))
def test_every_format_is_written_the_same_way_twice(name: str) -> None:
    write = FORMATS[name].write
    assert write(sample(), HEADER) == write(sample(), HEADER)
