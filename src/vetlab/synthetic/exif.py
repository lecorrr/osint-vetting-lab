"""A small EXIF writer for the fictional images: IFD0, the Exif and GPS sub-IFDs, and IFD1
with an embedded JPEG thumbnail, little-endian, as cameras write them.

Pillow writes EXIF but not an embedded thumbnail, and the thumbnail is what the "edited
after capture" check compares against, so the synthetic world writes its own.
"""

import struct
from collections.abc import Sequence
from dataclasses import dataclass

ASCII, SHORT, LONG, RATIONAL = 2, 3, 4, 5
EXIF_POINTER, GPS_POINTER = 0x8769, 0x8825
THUMBNAIL_OFFSET, THUMBNAIL_LENGTH, COMPRESSION = 0x0201, 0x0202, 0x0103
MAKE, MODEL, ORIENTATION, SOFTWARE, DATETIME = 0x010F, 0x0110, 0x0112, 0x0131, 0x0132
DATETIME_ORIGINAL, OFFSET_TIME_ORIGINAL = 0x9003, 0x9011


@dataclass(frozen=True)
class Tag:
    tag: int
    kind: int
    count: int
    data: bytes


def ascii_tag(tag: int, text: str) -> Tag:
    data = text.encode("ascii") + b"\0"
    return Tag(tag, ASCII, len(data), data)


def short_tag(tag: int, *values: int) -> Tag:
    return Tag(tag, SHORT, len(values), b"".join(struct.pack("<H", v) for v in values))


def long_tag(tag: int, *values: int) -> Tag:
    return Tag(tag, LONG, len(values), b"".join(struct.pack("<I", v) for v in values))


def rational_tag(tag: int, *values: tuple[int, int]) -> Tag:
    return Tag(tag, RATIONAL, len(values), b"".join(struct.pack("<II", *v) for v in values))


def degrees(value: float) -> tuple[tuple[int, int], ...]:
    """Decimal degrees as the three rationals EXIF uses: degrees, minutes, seconds."""
    value = abs(value)
    whole = int(value)
    minutes = int((value - whole) * 60)
    seconds = round(((value - whole) * 60 - minutes) * 60 * 100)
    return ((whole, 1), (minutes, 1), (seconds, 100))


def gps_tags(lat: float, lon: float) -> list[Tag]:
    return [
        ascii_tag(1, "N" if lat >= 0 else "S"),
        rational_tag(2, *degrees(lat)),
        ascii_tag(3, "E" if lon >= 0 else "W"),
        rational_tag(4, *degrees(lon)),
    ]


def _padded(data: bytes) -> int:
    return len(data) + len(data) % 2


def _ifd_size(tags: Sequence[Tag]) -> int:
    return 2 + 12 * len(tags) + 4 + sum(_padded(t.data) for t in tags if len(t.data) > 4)


def _ifd(tags: Sequence[Tag], start: int, next_ifd: int) -> bytes:
    """One IFD at `start`, its longer values right after the entries."""
    ordered = sorted(tags, key=lambda t: t.tag)
    entries, data = [], b""
    data_at = start + 2 + 12 * len(ordered) + 4
    for tag in ordered:
        if len(tag.data) <= 4:
            field = tag.data.ljust(4, b"\0")
        else:
            field = struct.pack("<I", data_at + len(data))
            data += tag.data.ljust(_padded(tag.data), b"\0")
        entries.append(struct.pack("<HHI", tag.tag, tag.kind, tag.count) + field)
    head = struct.pack("<H", len(ordered)) + b"".join(entries)
    return head + struct.pack("<I", next_ifd) + data


def exif_block(
    ifd0: Sequence[Tag],
    exif: Sequence[Tag] = (),
    gps: Sequence[Tag] = (),
    thumbnail: bytes | None = None,
) -> bytes:
    """The APP1 payload that Pillow's `exif=` takes: b"Exif\\0\\0" and a TIFF structure."""
    first = list(ifd0)
    if exif:
        first.append(long_tag(EXIF_POINTER, 0))
    if gps:
        first.append(long_tag(GPS_POINTER, 0))
    thumb_tags = [
        short_tag(COMPRESSION, 6),
        long_tag(THUMBNAIL_OFFSET, 0),
        long_tag(THUMBNAIL_LENGTH, 0),
    ]
    at_exif = 8 + _ifd_size(first)
    at_gps = at_exif + (_ifd_size(exif) if exif else 0)
    at_ifd1 = at_gps + (_ifd_size(gps) if gps else 0)
    at_thumbnail = at_ifd1 + (_ifd_size(thumb_tags) if thumbnail else 0)
    fixed = {
        EXIF_POINTER: at_exif,
        GPS_POINTER: at_gps,
        THUMBNAIL_OFFSET: at_thumbnail,
        THUMBNAIL_LENGTH: len(thumbnail or b""),
    }

    def pointing(tags: Sequence[Tag]) -> list[Tag]:
        return [long_tag(t.tag, fixed[t.tag]) if t.tag in fixed else t for t in tags]

    body = b"II*\0" + struct.pack("<I", 8)
    body += _ifd(pointing(first), 8, at_ifd1 if thumbnail else 0)
    if exif:
        body += _ifd(exif, at_exif, 0)
    if gps:
        body += _ifd(gps, at_gps, 0)
    if thumbnail:
        body += _ifd(pointing(thumb_tags), at_ifd1, 0) + thumbnail
    return b"Exif\0\0" + body
