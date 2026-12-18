"""A case's connections as files for other tools: GEXF for Gephi, GraphML for most other
graph tools, and CSV tables for Maltego."""

from collections.abc import Callable
from dataclasses import dataclass

from vetlab.core.graph import Graph
from vetlab.exports.common import Header
from vetlab.exports.gexf import to_gexf
from vetlab.exports.graphml import to_graphml
from vetlab.exports.maltego import to_maltego

__all__ = ["FORMATS", "ExportFormat", "Header"]


@dataclass(frozen=True)
class ExportFormat:
    suffix: str
    media_type: str
    write: Callable[[Graph, Header], bytes]


FORMATS = {
    "gexf": ExportFormat("gexf", "application/xml", to_gexf),
    "graphml": ExportFormat("graphml", "application/xml", to_graphml),
    "maltego": ExportFormat("maltego.zip", "application/zip", to_maltego),
}
