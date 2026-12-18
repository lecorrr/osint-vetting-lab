"""Small image files for the tests, with the metadata each test needs."""

import io
from collections.abc import Sequence

from PIL import Image, ImageDraw

from vetlab.synthetic.exif import (
    DATETIME,
    DATETIME_ORIGINAL,
    MAKE,
    MODEL,
    OFFSET_TIME_ORIGINAL,
    ORIENTATION,
    SOFTWARE,
    Tag,
    ascii_tag,
    exif_block,
    gps_tags,
    short_tag,
)


def scene(size: tuple[int, int] = (320, 240), mark: int = 0) -> Image.Image:
    """A picture with some structure, different for each `mark`."""
    image = Image.new("RGB", size, (235, 230, 220))
    draw = ImageDraw.Draw(image)
    width, height = size
    draw.rectangle((width // 8, height // 6, width // 2, height * 5 // 6), fill=(40, 60, 120))
    draw.ellipse((width * 5 // 8, height // 4, width * 7 // 8, height * 3 // 4), fill=(180, 40, 30))
    for index in range(mark):
        top = height // 10 + index * height // 12
        draw.rectangle((width // 2, top, width - 5, top + height // 20), fill=(20, 20, 20))
    return image


def encoded(image: Image.Image, kind: str = "JPEG", **options: object) -> bytes:
    out = io.BytesIO()
    image.save(out, kind, **options)
    return out.getvalue()


def thumbnail_of(image: Image.Image, side: int = 160) -> bytes:
    small = image.copy()
    small.thumbnail((side, side))
    return encoded(small, quality=85)


def jpeg(
    image: Image.Image | None = None,
    *,
    make: str | None = "Canon",
    model: str | None = "EOS 250D",
    software: str | None = None,
    taken: str | None = "2026:03:01 12:00:00",
    modified: str | None = None,
    offset: str | None = None,
    orientation: int | None = None,
    gps: Sequence[Tag] | tuple[float, float] | None = None,
    thumbnail: bytes | None = None,
    xmp: bytes | None = None,
) -> bytes:
    picture = image or scene()
    ifd0 = [ascii_tag(tag, text) for tag, text in ((MAKE, make), (MODEL, model)) if text]
    if software:
        ifd0.append(ascii_tag(SOFTWARE, software))
    if modified or taken:
        ifd0.append(ascii_tag(DATETIME, modified or taken or ""))
    if orientation:
        ifd0.append(short_tag(ORIENTATION, orientation))
    exif = [ascii_tag(DATETIME_ORIGINAL, taken)] if taken else []
    if offset:
        exif.append(ascii_tag(OFFSET_TIME_ORIGINAL, offset))
    gps_ifd = gps_tags(*gps) if isinstance(gps, tuple) else list(gps or [])
    block = exif_block(ifd0, exif, gps_ifd, thumbnail)
    if xmp:
        return encoded(picture, quality=92, exif=block, xmp=xmp)
    return encoded(picture, quality=92, exif=block)


def xmp_packet(creator: str, agents: Sequence[str] = ()) -> bytes:
    history = "".join(f'<rdf:li stEvt:action="saved" stEvt:softwareAgent="{a}"/>' for a in agents)
    return (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
        'xmlns:xmpMM="http://ns.adobe.com/xap/1.0/mm/" '
        'xmlns:stEvt="http://ns.adobe.com/xap/1.0/sType/ResourceEvent#" '
        f'xmp:CreatorTool="{creator}"><xmpMM:History><rdf:Seq>{history}</rdf:Seq>'
        "</xmpMM:History></rdf:Description></rdf:RDF></x:xmpmeta>"
    ).encode()
