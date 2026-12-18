"""What an image file says about itself, and which of that an analyst should look at.

An inspector reads the file (vetlab.imaging, in the capture service's container when there
is one) and reports facts: the camera, the software, the dates, the GPS position, the
embedded thumbnail, and perceptual hashes. Everything here works on those facts only.

None of the signals proves anything on its own. Metadata is easy to strip and not hard to
forge; a missing camera model is what a messenger leaves, and a GPS tag can be typed in.
The signals say where to look; the analyst decides, and the report shows both.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from urllib.parse import quote

from vetlab.core.geo import Coordinates, Place
from vetlab.core.imagehash import hamming
from vetlab.core.model import ReasonValue
from vetlab.errors import InvalidInputError

FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "TIFF")
MEDIA_TYPES = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
    "GIF": "image/gif",
    "TIFF": "image/tiff",
}
MAX_IMAGE_BYTES = 20 * 1024 * 1024
SIMILAR_DISTANCE = 10  # perceptual-hash bits; resized or recompressed copies stay well below
THUMBNAIL_CHANGED_PERCENT = 2.0  # share of the thumbnail's blocks that differ from the image
MODIFIED_AFTER_S = 60  # file change time this long after capture means it was saved again
EDITORS = (
    "photoshop",
    "lightroom",
    "gimp",
    "affinity",
    "pixelmator",
    "canva",
    "snapseed",
    "picsart",
    "paint.net",
    "krita",
    "photopea",
    "fotor",
    "facetune",
    "luminar",
)
_EXIF_TIME = re.compile(r"^\d{4}:\d{2}:\d{2} \d{2}:\d{2}:\d{2}")


_SIGNATURES = (
    (b"\xff\xd8\xff", "JPEG"),
    (b"\x89PNG\r\n\x1a\n", "PNG"),
    (b"GIF87a", "GIF"),
    (b"GIF89a", "GIF"),
    (b"II*\x00", "TIFF"),
    (b"MM\x00*", "TIFF"),
)


def sniff_format(data: bytes) -> str:
    """The format the file's first bytes announce, read without decoding anything."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    for signature, name in _SIGNATURES:
        if data.startswith(signature):
            return name
    raise InvalidInputError(f"the file is not an image in one of {', '.join(FORMATS)}")


class Provenance(StrEnum):
    SUBMITTED = "submitted"  # the candidate gave it to the employer
    FOUND_ONLINE = "found_online"  # on a public page; source_url says where
    OTHER = "other"


class Depicts(StrEnum):
    DOCUMENT = "document"
    PLACE = "place"
    OBJECT = "object"
    PERSON = "person"
    OTHER = "other"


@dataclass(frozen=True)
class Gps:
    point: Coordinates
    altitude_m: float | None = None


@dataclass(frozen=True)
class ImageFacts:
    format: str
    width: int
    height: int
    has_exif: bool = False
    camera_make: str | None = None
    camera_model: str | None = None
    software: str | None = None
    taken_at: str | None = None  # as the file has it: "YYYY:MM:DD HH:MM:SS"
    modified_at: str | None = None
    offset: str | None = None  # "+03:00", when the camera recorded its time zone
    orientation: int | None = None
    gps: Gps | None = None
    gps_note: str | None = None  # GPS fields that are there but cannot be a position
    creator_tool: str | None = None  # XMP
    history: tuple[str, ...] = ()  # XMP: the software that saved each version
    decoder_notes: tuple[str, ...] = ()  # what the decoder complained about, if anything


@dataclass(frozen=True)
class Fingerprint:
    average: int
    difference: int
    perceptual: int


@dataclass(frozen=True)
class ThumbnailCheck:
    """The thumbnail a camera embeds in the file, compared with the image itself. Editors
    that do not rewrite it leave the original picture there."""

    changed_percent: float  # share of 8x8 blocks whose brightness differs clearly
    distance: int  # difference-hash bits


@dataclass(frozen=True)
class ImageReport:
    facts: ImageFacts
    fingerprint: Fingerprint
    thumbnail: ThumbnailCheck | None
    preview_png: bytes  # the image as shown, re-encoded and at most 900 px each way
    thumbnail_png: bytes | None  # the embedded thumbnail, re-encoded


@dataclass(frozen=True)
class DownloadedImage:
    requested_url: str
    final_url: str
    media_type: str
    data: bytes
    retrieved_at: datetime


class Inspector(Protocol):
    def inspect(self, data: bytes) -> ImageReport: ...


class Downloader(Protocol):
    def download(self, url: str) -> DownloadedImage: ...


@dataclass(frozen=True)
class Known:
    """An image to compare with: one already in the case, or one in the reference library."""

    ref: str
    label: str
    fingerprint: Fingerprint


class SignalCode(StrEnum):
    NO_CAMERA_METADATA = "no_camera_metadata"
    EDITING_SOFTWARE = "editing_software"
    MODIFIED_AFTER_TAKEN = "modified_after_taken"
    THUMBNAIL_DIFFERS = "thumbnail_differs"
    LOCATION = "location"
    HOSTILE_STATE_LOCATION = "hostile_state_location"
    NEAR_HOSTILE_STATE = "near_hostile_state"
    GPS_UNUSABLE = "gps_unusable"
    NEAR_DUPLICATE = "near_duplicate"
    REFERENCE_MATCH = "reference_match"


# Signals worth an analyst's attention; the rest describe the file.
WARNINGS = frozenset(
    {
        SignalCode.EDITING_SOFTWARE,
        SignalCode.MODIFIED_AFTER_TAKEN,
        SignalCode.THUMBNAIL_DIFFERS,
        SignalCode.HOSTILE_STATE_LOCATION,
        SignalCode.NEAR_HOSTILE_STATE,
        SignalCode.REFERENCE_MATCH,
    }
)


@dataclass(frozen=True)
class Signal:
    code: SignalCode
    values: Mapping[str, ReasonValue] = field(default_factory=dict)

    @property
    def warning(self) -> bool:
        return self.code in WARNINGS


def assess(
    facts: ImageFacts,
    *,
    place: Place | None,
    hostile_states: frozenset[str],
    thumbnail: ThumbnailCheck | None,
    similar: Sequence[tuple[Known, int]] = (),
    references: Sequence[tuple[Known, int]] = (),
) -> tuple[Signal, ...]:
    """The signals for one image. `place` is where its GPS position lies, if it has one."""
    signals = [*_metadata(facts), *_location(facts, place, hostile_states)]
    if thumbnail is not None and thumbnail.changed_percent >= THUMBNAIL_CHANGED_PERCENT:
        signals.append(
            Signal(
                SignalCode.THUMBNAIL_DIFFERS,
                {"changed_percent": round(thumbnail.changed_percent, 1)},
            )
        )
    signals += [
        Signal(SignalCode.NEAR_DUPLICATE, {"ref": k.ref, "label": k.label, "distance": d})
        for k, d in similar
    ]
    signals += [
        Signal(SignalCode.REFERENCE_MATCH, {"ref": k.ref, "label": k.label, "distance": d})
        for k, d in references
    ]
    return tuple(signals)


def _metadata(facts: ImageFacts) -> list[Signal]:
    signals = []
    if not (facts.camera_make or facts.camera_model or facts.taken_at):
        signals.append(Signal(SignalCode.NO_CAMERA_METADATA, {"format": facts.format}))
    editor = editing_software(facts)
    if editor is not None:
        signals.append(Signal(SignalCode.EDITING_SOFTWARE, {"software": editor}))
    taken, modified = exif_time(facts.taken_at), exif_time(facts.modified_at)
    if taken and modified and (modified - taken).total_seconds() > MODIFIED_AFTER_S:
        signals.append(
            Signal(
                SignalCode.MODIFIED_AFTER_TAKEN,
                {"taken": taken.isoformat(" "), "modified": modified.isoformat(" ")},
            )
        )
    return signals


def _location(
    facts: ImageFacts, place: Place | None, hostile_states: frozenset[str]
) -> list[Signal]:
    if facts.gps_note:
        return [Signal(SignalCode.GPS_UNUSABLE, {"note": facts.gps_note})]
    if facts.gps is None:
        return []
    point = facts.gps.point
    country = place.country if place else None
    nearby = sorted(place.nearby) if place else []
    signals = [
        Signal(
            SignalCode.LOCATION,
            {
                "lat": round(point.lat, 6),
                "lon": round(point.lon, 6),
                "country": country or "",
                "nearby": ",".join(nearby),
                "on_coast": bool(place and place.on_coast),
            },
        )
    ]
    if country in hostile_states:
        signals.append(Signal(SignalCode.HOSTILE_STATE_LOCATION, {"country": country or ""}))
    else:
        hostile_nearby = [code for code in nearby if code in hostile_states]
        if hostile_nearby:
            signals.append(
                Signal(
                    SignalCode.NEAR_HOSTILE_STATE,
                    {"country": country or "", "nearby": ",".join(hostile_nearby)},
                )
            )
    return signals


def editing_software(facts: ImageFacts) -> str | None:
    """The first image editor named by the file's software fields, as the file names it."""
    for text in (facts.software, facts.creator_tool, *facts.history):
        if text and any(editor in text.lower() for editor in EDITORS):
            return text
    return None


def exif_time(text: str | None) -> datetime | None:
    """A date as EXIF writes it, without a zone (cameras record local time)."""
    if not text or not _EXIF_TIME.match(text):
        return None
    try:
        return datetime.strptime(text[:19], "%Y:%m:%d %H:%M:%S")  # noqa: DTZ007 - local time
    except ValueError:
        return None


def similar(
    fingerprint: Fingerprint, known: Iterable[Known], max_distance: int = SIMILAR_DISTANCE
) -> list[tuple[Known, int]]:
    """Known images whose perceptual hash is within `max_distance` bits, closest first."""
    close = [(k, hamming(fingerprint.perceptual, k.fingerprint.perceptual)) for k in known]
    return sorted(
        ((k, d) for k, d in close if d <= max_distance), key=lambda pair: (pair[1], pair[0].ref)
    )


@dataclass(frozen=True)
class SearchLink:
    engine: str
    url: str


def reverse_search_links(
    provenance: Provenance, depicts: Depicts, source_url: str | None
) -> tuple[SearchLink, ...]:
    """Links that ask a search engine for other copies of a public image, for the analyst to
    open by hand. The engine fetches the image from where it was found; nothing is uploaded.

    None for an image the candidate submitted, which is not public, and none for a photo of
    a person, because searching by someone's face is face recognition. Yandex is left out:
    Ukraine has sanctioned it and blocks its sites."""
    if provenance is not Provenance.FOUND_ONLINE or depicts is Depicts.PERSON or not source_url:
        return ()
    encoded = quote(source_url, safe="")
    return (
        SearchLink("Google Lens", f"https://lens.google.com/uploadbyurl?url={encoded}"),
        SearchLink(
            "Bing Visual Search",
            f"https://www.bing.com/images/search?view=detailv2&iss=sbi&q=imgurl:{encoded}",
        ),
        SearchLink("TinEye", f"https://tineye.com/search?url={encoded}"),
    )


def reverse_search_withheld(provenance: Provenance, depicts: Depicts) -> str | None:
    """Why there are no reverse-search links, for the report."""
    if depicts is Depicts.PERSON:
        return "person"
    if provenance is not Provenance.FOUND_ONLINE:
        return "not_public"
    return None
