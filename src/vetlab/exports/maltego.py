"""Maltego: a ZIP of CSV tables, one per kind of link (person to company, company to
company and so on), for the "Import a 3rd Party Table" wizard of Maltego Graph (Desktop),
with a README that walks through it.

One table per kind of link keeps every column of a file one entity type, so a mapping
made for one file fits every case's file of the same name.
"""

import csv
import io
import zipfile
from datetime import datetime

from vetlab.core.graph import Graph, NodeKind
from vetlab.exports.common import EdgeRow, Header, NodeRow, edge_rows, node_rows

ENTITY_TYPES = {
    NodeKind.PERSON: "maltego.Person",
    NodeKind.ORGANISATION: "maltego.Company",
    NodeKind.COURT_CASE: "maltego.Phrase",  # Maltego has no court case entity
}
_FILE_NAMES = {
    NodeKind.PERSON: "person",
    NodeKind.ORGANISATION: "company",
    NodeKind.COURT_CASE: "court-case",
}
COLUMNS = (
    "label",
    "relations",
    "basis",
    "status",
    "firm",
    "share_percent",
    "since",
    "until",
    "source_identifier",
    "source_country",
    "source_flags",
    "target_identifier",
    "target_country",
    "target_flags",
    "evidence",
)
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")

_README = """\
{description}
Exported {exported} by {creator}

Each CSV file holds the links between two kinds of entity, one link per row:
{files}
The first row names the columns. Its first two cells are the Maltego entity types
of the first two columns: the entity a link starts from and the one it ends at.

To import a file into Maltego Graph (Desktop):
1. On the Import | Export tab, choose "Import a 3rd Party Table" and select
   the file.
2. Connectivity: choose Sequential, so the entity in the first column is linked
   to the entity in the second.
3. Map Columns to Entities: set the first row to "Row is Headers". Map the first
   column to the entity type in its heading and the second column to the type in
   its heading. The identifier, country and flags columns can be mapped onto
   properties of the same two entities.
4. Map Columns to Links: map "label" onto the link, and any other column worth
   keeping on it ("basis", "status", "evidence").
5. Settings: to add several files to one graph, merge each import into the open
   graph.

A firm link rests on a register or court record the analyst confirmed. Links
that rest on the candidate's own claim or on a match nobody has decided yet are
not firm; "links" says which, link by link.

Maltego treats entities of one type with the same value as one entity, so two
people or companies with the same name become one. People here have no
identifier: registers do not publish one for them.

The "evidence" column lists evidence ids. The case's report lists the same
evidence, and GET /v1/cases/<case id>/evidence/<evidence id> returns a copy.

Cells that begin with =, +, - or @ start with an apostrophe here, so that a
spreadsheet opening the file shows them as text rather than running them.

These files hold personal data about the candidate and the people linked to
them. Keep and destroy them under the same rules as the case file.
"""


def to_maltego(graph: Graph, header: Header) -> bytes:
    nodes = node_rows(graph)
    by_id = {row.id: row for row in nodes}
    tables: dict[tuple[NodeKind, NodeKind], list[list[str]]] = {}
    for edge in edge_rows(graph, nodes):
        source, target = by_id[edge.source], by_id[edge.target]
        tables.setdefault((source.kind, target.kind), []).append(_row(edge, source, target))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        names = []
        for (source_kind, target_kind), rows in sorted(tables.items()):
            name = f"{_FILE_NAMES[source_kind]}-to-{_FILE_NAMES[target_kind]}.csv"
            heading = [ENTITY_TYPES[source_kind], ENTITY_TYPES[target_kind], *COLUMNS]
            _add(archive, name, _csv([heading, *rows]), header.exported_at)
            names.append(f"  {name:<32}{len(rows)} link{'' if len(rows) == 1 else 's'}")
        readme = _README.format(
            description=header.description,
            exported=f"{header.exported_at:%Y-%m-%d %H:%M} UTC",
            creator=header.creator,
            files="\n".join(names) or "  (no links)",
        )
        _add(archive, "README.txt", readme.encode(), header.exported_at)
    return buffer.getvalue()


def _row(edge: EdgeRow, source: NodeRow, target: NodeRow) -> list[str]:
    return [
        source.label,
        target.label,
        edge.label,
        edge.relations,
        edge.basis,
        edge.status,
        "yes" if edge.firm else "no",
        "" if edge.share_percent is None else f"{edge.share_percent:g}",
        edge.since,
        edge.until,
        source.identifier,
        source.country,
        source.flags,
        target.identifier,
        target.country,
        target.flags,
        edge.evidence,
    ]


def _csv(rows: list[list[str]]) -> bytes:
    """UTF-8 with a byte order mark, which spreadsheets need to read Cyrillic; the mark
    sits in the heading row, which the import skips."""
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\r\n")
    for row in rows:
        writer.writerow([_inert(cell) for cell in row])
    return text.getvalue().encode("utf-8-sig")


def _inert(cell: str) -> str:
    """Register data is outside input: a name such as "=HYPERLINK(...)" must stay text."""
    return f"'{cell}" if cell.startswith(_FORMULA_STARTS) else cell


def _add(archive: zipfile.ZipFile, name: str, data: bytes, when: datetime) -> None:
    entry = zipfile.ZipInfo(name, date_time=when.timetuple()[:6])
    entry.compress_type = zipfile.ZIP_DEFLATED
    archive.writestr(entry, data)
