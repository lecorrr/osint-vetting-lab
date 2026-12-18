"""OpenSanctions' simplified CSV export (targets.simple.csv) read as entities.

The bulk files are free without a key for non-commercial use; screening for an employer is
commercial use and needs OpenSanctions' data licence. Screening runs against a local import
of the file, so candidates' names never leave the machine. Multi-valued cells are
themselves semicolon-separated CSV, as the format's documentation describes.
"""

import csv
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TextIO

from vetlab.core.records import ORGANISATION_SCHEMAS, PERSON_SCHEMAS, EntityKind, SanctionsEntity
from vetlab.errors import DataFormatError

__all__ = ["DOWNLOAD_URL", "SOURCE", "EntityKind", "ParseStats", "SanctionsEntity", "read_entities"]

SOURCE = "opensanctions"
DOWNLOAD_URL = "https://data.opensanctions.org/datasets/latest/default/targets.simple.csv"
REQUIRED_COLUMNS = frozenset(
    {
        "id",
        "schema",
        "name",
        "aliases",
        "birth_date",
        "countries",
        "identifiers",
        "sanctions",
        "dataset",
        "first_seen",
        "last_seen",
        "last_change",
    }
)
# Some cells (aliases, addresses) of large entities run to megabytes.
FIELD_SIZE_LIMIT = 16 * 1024 * 1024


@dataclass
class ParseStats:
    rows: int = 0
    kept: int = 0
    skipped_schema: int = 0


def read_entities(stream: TextIO, stats: ParseStats | None = None) -> Iterator[SanctionsEntity]:
    """Entities that can be people or organisations; vessels and aircraft are skipped."""
    stats = stats if stats is not None else ParseStats()
    csv.field_size_limit(FIELD_SIZE_LIMIT)
    reader = csv.DictReader(stream)
    missing = REQUIRED_COLUMNS - set(reader.fieldnames or ())
    if missing:
        raise DataFormatError(f"OpenSanctions CSV lacks the columns {sorted(missing)}")
    for row in reader:
        stats.rows += 1
        schema = row["schema"] or ""
        if schema not in PERSON_SCHEMAS | ORGANISATION_SCHEMAS:
            stats.skipped_schema += 1
            continue
        if not row["id"] or not row["name"]:
            raise DataFormatError(f"OpenSanctions CSV row {stats.rows} has no id or name")
        stats.kept += 1
        yield _entity(row)


def _entity(row: dict[str, str | None]) -> SanctionsEntity:
    sanctions = _cell(row.get("sanctions"))
    datasets = _cell(row.get("dataset"))
    return SanctionsEntity(
        entity_id=row["id"] or "",
        schema=row["schema"] or "",
        kind=_kind(sanctions, datasets),
        name=row["name"] or "",
        aliases=_cell(row.get("aliases")),
        birth_dates=_cell(row.get("birth_date")),
        countries=tuple(code.upper() for code in _cell(row.get("countries"))),
        identifiers=_cell(row.get("identifiers")),
        sanctions=sanctions,
        program_ids=_cell(row.get("program_ids")),
        datasets=datasets,
        first_seen=row.get("first_seen") or "",
        last_seen=row.get("last_seen") or "",
        last_change=row.get("last_change") or "",
    )


def _cell(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    values = next(csv.reader([value], delimiter=";"))
    return tuple(item.strip() for item in values if item.strip())


def _kind(sanctions: tuple[str, ...], datasets: tuple[str, ...]) -> EntityKind:
    if sanctions:
        return EntityKind.SANCTIONED
    if any("pep" in name or "politician" in name for name in datasets):
        return EntityKind.PEP
    return EntityKind.OTHER
