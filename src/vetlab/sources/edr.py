"""Ukraine's Unified State Register (ЄДР) open-data export of legal entities, UO.zip.

The Ministry of Justice resumed publishing it on 19 January 2026 without contact details,
exact addresses and activity codes. The archive holds one windows-1251 XML file of
SUBJECT records (about 3 GB for two million entities), so it is streamed, never loaded.
Its text fields have their own small grammars, read here:

  FOUNDER      NAME; [EDRPOU]; [громадянство: X]; розмір частки - 1 000,00 грн.
  BENEFICIARY  NAME; громадянство: X; <influence>; відсоток частки - N
               or "причина відсутності: <reason>" when no beneficial owner is filed
  SIGNER       NAME; <powers> - керівник     (or "NAME - представник")
  MEMBER       NAME; <position on a governing body>

EDRPOU is not unique in the export: a company can appear twice, live and terminated. The
importer keeps the live record.
"""

import re
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import IO
from xml.etree.ElementTree import Element

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import iterparse

from vetlab.core.identifiers import normalize_edrpou
from vetlab.core.records import EdrRole as Role
from vetlab.core.records import EdrSubject as Subject
from vetlab.core.records import RoleKind
from vetlab.errors import DataFormatError

__all__ = [
    "DATASET_PAGE",
    "SOURCE",
    "ParseStats",
    "Role",
    "RoleKind",
    "Subject",
    "open_uo_xml",
    "parse_amount",
    "parse_beneficiary",
    "parse_first_date",
    "parse_founder",
    "parse_member",
    "parse_signer",
    "profile_fields",
    "read_subjects",
]

SOURCE = "ua_edr"
DATASET_PAGE = "https://data.gov.ua/dataset/a1799820-195b-4982-8141-6e84f58103e7"
MAX_XML_BYTES = 8 * 1024**3
MAX_COMPRESSION_RATIO = 50

_DATE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")
_CODE = re.compile(r"\d{6,10}")
_SHARE_UAH = re.compile(r"розмір\s+частки\s*[-–:]?\s*([\d\s\u00a0.,]+?)\s*грн", re.IGNORECASE)
_PERCENT_INDIRECT = re.compile(
    r"відсоток\s+частки\s*\(непрямий\s+вплив\)\s*[-–:]?\s*([\d.,]+)", re.IGNORECASE
)
_PERCENT_DIRECT = re.compile(r"відсоток\s+частки\s*(?!\()[-–:]?\s*([\d.,]+)", re.IGNORECASE)
_ROLE_TAIL = re.compile(r"\s+-\s+(керівник|представник)\s*$", re.IGNORECASE)
_ABSENCE = "причина відсутності"
_CITIZENSHIP = "громадянство"


@dataclass
class ParseStats:
    subjects: int = 0
    without_code: int = 0


@contextmanager
def open_uo_xml(archive: Path) -> Iterator[IO[bytes]]:
    """The legal-entity XML inside UO.zip, after checking it is not a decompression bomb."""
    try:
        bundle = zipfile.ZipFile(archive)
    except zipfile.BadZipFile as error:
        raise DataFormatError(f"{archive.name} is not a zip archive") from error
    with bundle:
        members = [info for info in bundle.infolist() if info.filename.lower().endswith(".xml")]
        if len(members) > 1:
            members = [info for info in members if "uo" in Path(info.filename).name.lower()]
        if len(members) != 1:
            raise DataFormatError(f"{archive.name} should hold one legal-entity XML file")
        member = members[0]
        if member.file_size > MAX_XML_BYTES or (
            member.compress_size and member.file_size / member.compress_size > MAX_COMPRESSION_RATIO
        ):
            raise DataFormatError(f"{member.filename} is implausibly large for the register export")
        with bundle.open(member) as stream:
            yield stream


def read_subjects(stream: IO[bytes], stats: ParseStats | None = None) -> Iterator[Subject]:
    """Stream SUBJECT records. The XML declares its own encoding (windows-1251)."""
    stats = stats if stats is not None else ParseStats()
    root: Element | None = None
    try:
        for event, element in iterparse(stream, events=("start", "end")):
            if root is None and event == "start":
                root = element
            if event != "end" or element.tag != "SUBJECT":
                continue
            stats.subjects += 1
            subject = _subject(element)
            if subject is None:
                stats.without_code += 1
            else:
                yield subject
            if root is not None:
                root.clear()  # keep memory flat over millions of records
    except SyntaxError as error:  # xml.etree's ParseError
        raise DataFormatError(f"register XML is malformed: {error}") from error
    except DefusedXmlException as error:  # entities or external references
        raise DataFormatError(f"register XML was refused: {error}") from error


def _subject(element: Element) -> Subject | None:
    edrpou = normalize_edrpou(_text(element, "EDRPOU") or "")
    name = _text(element, "NAME")
    if edrpou is None or not name:
        return None
    registration = _text(element, "REGISTRATION")
    beneficiaries = _children(element, "BENEFICIARIES/BENEFICIARY")
    absence = next((text for text in beneficiaries if text.lower().startswith(_ABSENCE)), None)
    roles = (
        [parse_founder(text) for text in _children(element, "FOUNDERS/FOUNDER")]
        + [parse_beneficiary(text) for text in beneficiaries if text != absence]
        + [parse_signer(text) for text in _children(element, "SIGNERS/SIGNER")]
        + [parse_member(text) for text in _children(element, "MEMBERS/MEMBER")]
    )
    return Subject(
        edrpou=edrpou,
        name=name,
        short_name=_text(element, "SHORT_NAME"),
        legal_form=_text(element, "OPF"),
        status=_text(element, "STAN"),
        registration=registration,
        registered_on=parse_first_date(registration or ""),
        capital_uah=parse_amount(_text(element, "AUTHORIZED_CAPITAL") or ""),
        executive_power=_text(element, "EXECUTIVE_POWER/NAME"),
        beneficiary_absence=absence.split(":", 1)[-1].strip() if absence else None,
        roles=tuple(role for role in roles if role.name),
    )


def _text(element: Element, path: str) -> str | None:
    value = element.findtext(path)
    return value.strip() or None if value is not None else None


def _children(element: Element, path: str) -> list[str]:
    return [text for child in element.findall(path) if (text := (child.text or "").strip())]


def parse_founder(raw: str) -> Role:
    parts = [part.strip() for part in raw.split(";") if part.strip()]
    code = next((normalize_edrpou(p) for p in parts[1:] if _CODE.fullmatch(p)), None)
    share = _SHARE_UAH.search(raw)
    return Role(
        RoleKind.FOUNDER,
        parts[0] if parts else "",
        raw,
        citizenship=_labelled(parts, _CITIZENSHIP),
        code=code,
        share_uah=parse_amount(share.group(1)) if share else None,
    )


def parse_beneficiary(raw: str) -> Role:
    parts = [part.strip() for part in raw.split(";") if part.strip()]
    indirect = _PERCENT_INDIRECT.search(raw)
    direct = _PERCENT_DIRECT.search(_PERCENT_INDIRECT.sub(" ", raw))
    percent = direct or indirect
    influence = next(
        (p for p in parts[1:] if "вплив" in p.lower() and "відсоток" not in p.lower()), None
    )
    return Role(
        RoleKind.BENEFICIARY,
        parts[0] if parts else "",
        raw,
        citizenship=_labelled(parts, _CITIZENSHIP),
        share_percent=parse_amount(percent.group(1)) if percent else None,
        position=influence,
    )


def parse_signer(raw: str) -> Role:
    name, _, rest = raw.partition(";")
    tail = _ROLE_TAIL.search(raw)
    name = _ROLE_TAIL.sub("", name).strip()
    position = tail.group(1).lower() if tail else (rest.strip() or None)
    return Role(RoleKind.SIGNER, name, raw, position=position)


def parse_member(raw: str) -> Role:
    name, _, position = raw.partition(";")
    return Role(RoleKind.MEMBER, name.strip(), raw, position=position.strip() or None)


def _labelled(parts: list[str], label: str) -> str | None:
    for part in parts[1:]:
        if part.lower().startswith(label):
            return part.split(":", 1)[-1].strip() or None
    return None


def parse_amount(text: str) -> Decimal | None:
    """A Ukrainian-written number such as "1 000 000,50" or "0.84"."""
    cleaned = re.sub(r"[\s\u00a0]", "", text).replace(",", ".")
    if not cleaned:
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def parse_first_date(text: str) -> date | None:
    """The first dd.mm.yyyy date in a text field, such as REGISTRATION."""
    match = _DATE.search(text)
    if match is None:
        return None
    day, month, year = (int(part) for part in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def profile_fields(stream: IO[bytes], limit: int | None = None) -> dict[str, dict[str, int]]:
    """The shapes of a real export's fields, with every digit shown as 9 and no names:
    element counts, status values, REGISTRATION shapes and how many parts the owner fields
    have. For checking this parser against a new export before importing it."""
    profile: dict[str, dict[str, int]] = {
        "elements": {},
        "status": {},
        "registration": {},
        "founder_parts": {},
        "beneficiary_kinds": {},
        "signer_tails": {},
    }
    seen = 0
    for _, element in iterparse(stream, events=("end",)):
        _count(profile["elements"], element.tag)
        if element.tag != "SUBJECT":
            continue
        seen += 1
        _count(profile["status"], _text(element, "STAN") or "(none)")
        _count(profile["registration"], re.sub(r"\d", "9", _text(element, "REGISTRATION") or ""))
        for text in _children(element, "FOUNDERS/FOUNDER"):
            _count(profile["founder_parts"], str(len([p for p in text.split(";") if p.strip()])))
        for text in _children(element, "BENEFICIARIES/BENEFICIARY"):
            kind = "absence" if text.lower().startswith(_ABSENCE) else "named"
            _count(profile["beneficiary_kinds"], kind)
        for text in _children(element, "SIGNERS/SIGNER"):
            tail = _ROLE_TAIL.search(text)
            _count(profile["signer_tails"], tail.group(1).lower() if tail else "(none)")
        element.clear()
        if limit is not None and seen >= limit:
            break
    return profile


def _count(counter: dict[str, int], key: str) -> None:
    counter[key] = counter.get(key, 0) + 1
