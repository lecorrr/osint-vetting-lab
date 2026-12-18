"""The fictional images: drawn here, with metadata written as cameras and editors write it.

Every picture carries "SYNTHETIC SAMPLE" in red, and every name, company and institution
on it is invented, so none of them can pass for a real document.

- diploma: a phone photo of Lishchynska's diploma, taken in Kharkiv. Nothing stands out.
- warehouse: a photo on the news site's article about Ostapchuk's company. Its GPS tag
  puts it in Belgorod, Russia, and its clock is on Moscow time.
- letter: the reference letter Savchyn submitted. Photoshop saved it two years after the
  phone took it, and the thumbnail inside the file still shows the letter before the
  edit: another job title, other dates, and no seal.
- letter_template: a fill-in template of that letter, as sold on a forgery site. Only its
  fingerprints go into the reference library.
"""

import io
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cache

from PIL import Image, ImageDraw, ImageFont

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

SAMPLE = "SYNTHETIC SAMPLE - NOT A REAL DOCUMENT"
KHARKIV = (49.99350, 36.23040)
BELGOROD = (50.59580, 36.58730)
PHOTOSHOP = "Adobe Photoshop 25.0 (Windows)"
_RED = (196, 30, 40)
_INK = (28, 32, 44)
_SEAL = (36, 70, 170)


@dataclass(frozen=True)
class SyntheticImage:
    name: str
    data: bytes
    media_type: str


@cache
def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


def _exif_time(moment: datetime) -> str:
    return f"{moment:%Y:%m:%d %H:%M:%S}"


def _jpeg(image: Image.Image, exif: bytes, quality: int = 88, xmp: bytes | None = None) -> bytes:
    out = io.BytesIO()
    extra = {"xmp": xmp} if xmp else {}
    image.save(out, "JPEG", quality=quality, exif=exif, **extra)
    return out.getvalue()


def _thumbnail(image: Image.Image) -> bytes:
    """A camera's thumbnail: the whole frame in at most 160x160, as a small JPEG."""
    small = image.copy()
    small.thumbnail((160, 160), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    small.save(out, "JPEG", quality=80)
    return out.getvalue()


def _camera(
    make: str, model: str, taken: datetime, offset: str, software: str | None = None
) -> tuple[list[Tag], list[Tag]]:
    ifd0 = [ascii_tag(MAKE, make), ascii_tag(MODEL, model), short_tag(ORIENTATION, 1)]
    ifd0.append(ascii_tag(DATETIME, _exif_time(taken)))
    if software:
        ifd0.append(ascii_tag(SOFTWARE, software))
    exif = [
        ascii_tag(DATETIME_ORIGINAL, _exif_time(taken)),
        ascii_tag(OFFSET_TIME_ORIGINAL, offset),
    ]
    return ifd0, exif


def _marked(draw: ImageDraw.ImageDraw, width: int, y: int, size: int = 26) -> None:
    text_width = draw.textlength(SAMPLE, font=_font(size))
    draw.text(((width - text_width) / 2, y), SAMPLE, font=_font(size), fill=_RED)


def diploma(now: datetime) -> SyntheticImage:
    paper = Image.new("RGB", (1100, 780), (250, 246, 232))
    draw = ImageDraw.Draw(paper)
    draw.rectangle((24, 24, 1075, 755), outline=(150, 120, 60), width=10)
    _marked(draw, 1100, 50)
    lines = (
        ("DIPLOMA", 64, 120),
        ("Master of Science in Data Analysis", 34, 240),
        ("awarded to", 26, 310),
        ("Oksana Lishchynska", 52, 360),
        ("Kharkiv Institute of Applied Data (fictional), 2016", 26, 470),
    )
    for text, size, y in lines:
        width = draw.textlength(text, font=_font(size))
        draw.text(((1100 - width) / 2, y), text, font=_font(size), fill=_INK)
    draw.ellipse((485, 540, 615, 670), outline=(150, 120, 60), width=6)
    _marked(draw, 1100, 700)
    photo = Image.new("RGB", (1600, 1200), (122, 86, 58))
    tilted = paper.rotate(
        2.5, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=(122, 86, 58)
    )
    photo.paste(tilted, ((1600 - tilted.width) // 2, (1200 - tilted.height) // 2))
    taken = (now - timedelta(days=5)).replace(hour=18, minute=42, second=10, microsecond=0)
    ifd0, exif = _camera("Xiaomi", "Redmi Note 12", taken, "+02:00")
    block = exif_block(ifd0, exif, gps_tags(*KHARKIV), _thumbnail(photo))
    return SyntheticImage("diploma", _jpeg(photo, block), "image/jpeg")


def warehouse() -> SyntheticImage:
    photo = Image.new("RGB", (1600, 1200), (214, 206, 188))
    draw = ImageDraw.Draw(photo)
    draw.rectangle((0, 820, 1600, 1200), fill=(120, 122, 126))
    for x in (120, 620, 1120):
        draw.rectangle((x, 180, x + 380, 860), outline=(70, 74, 82), width=14)
        for level, y in enumerate((300, 520, 740)):
            draw.rectangle((x, y, x + 380, y + 14), fill=(70, 74, 82))
            for box in range(2):
                left = x + 30 + box * 170
                top = y - 110
                draw.rectangle((left, top, left + 150, y - 4), fill=(178, 138, 92))
                label = f"RM-{433 + level * 10 + box}"
                draw.rectangle((left + 25, top + 30, left + 125, top + 70), fill=(245, 245, 240))
                draw.text((left + 34, top + 38), label, font=_font(24), fill=_INK)
    _marked(draw, 1600, 1140, 30)
    taken = datetime(2025, 3, 14, 10, 22, 31)  # noqa: DTZ001 - a camera's local clock
    ifd0, exif = _camera("samsung", "SM-S918B", taken, "+03:00")
    block = exif_block(ifd0, exif, gps_tags(*BELGOROD), _thumbnail(photo))
    return SyntheticImage("warehouse", _jpeg(photo, block), "image/jpeg")


def _letter(name: str, role: str, *, seal: bool) -> Image.Image:
    page = Image.new("RGB", (1240, 1754), (255, 255, 255))
    draw = ImageDraw.Draw(page)
    draw.rectangle((0, 0, 1240, 190), fill=(24, 44, 92))
    draw.text((90, 52), "NORTHGATE SIGNALS LTD", font=_font(64), fill=(255, 255, 255))
    draw.text(
        (92, 132), "12 Harbour Row, Leeds (fictional address)", font=_font(26), fill=(205, 214, 235)
    )
    _marked(draw, 1240, 210)
    draw.text((90, 280), "2 November 2024", font=_font(28), fill=_INK)
    draw.text((90, 360), "REFERENCE", font=_font(56), fill=_INK)
    draw.text((90, 460), "To whom it may concern,", font=_font(30), fill=_INK)
    draw.text((90, 540), "This is to confirm that", font=_font(30), fill=_INK)
    draw.text((90, 600), name, font=_font(52), fill=_INK)
    draw.text((90, 690), "worked for Northgate Signals Ltd as", font=_font(30), fill=_INK)
    draw.text((90, 750), role, font=_font(46), fill=_INK)
    for index, y in enumerate(range(860, 1180, 64)):
        width = 1000 if index % 3 else 760
        draw.rectangle((90, y, 90 + width, y + 16), fill=(150, 154, 164))
    draw.line([(100, 1330), (180, 1290), (240, 1345), (330, 1300), (420, 1335)], fill=_INK, width=5)
    draw.text((90, 1370), "Managing Director", font=_font(30), fill=_INK)
    if seal:
        draw.ellipse((760, 1220, 1060, 1520), fill=(206, 220, 250), outline=_SEAL, width=10)
        draw.ellipse((800, 1260, 1020, 1480), outline=_SEAL, width=5)
        for text, y in (("NORTHGATE", 1335), ("SIGNALS", 1380)):
            shift = draw.textlength(text, font=_font(30)) / 2
            draw.text((910 - shift, y), text, font=_font(30), fill=_SEAL)
    _marked(draw, 1240, 1680)
    return page


def letter(now: datetime) -> SyntheticImage:
    edited = _letter("Veronika Savchyn", "Head of Data, March 2019 - May 2023", seal=True)
    original = _letter("Veronika Savchyn", "Data Analyst, June 2021 - May 2023", seal=False)
    taken = datetime(2024, 11, 2, 15, 40, 11)  # noqa: DTZ001 - a camera's local clock
    saved = (now - timedelta(days=21)).replace(hour=22, minute=13, second=5, microsecond=0)
    ifd0, exif = _camera("Apple", "iPhone 13", taken, "+02:00", PHOTOSHOP)
    ifd0 = [t for t in ifd0 if t.tag != DATETIME] + [ascii_tag(DATETIME, _exif_time(saved))]
    block = exif_block(ifd0, exif, thumbnail=_thumbnail(original))
    xmp = _xmp(saved)
    return SyntheticImage("letter", _jpeg(edited, block, quality=90, xmp=xmp), "image/jpeg")


def letter_template() -> SyntheticImage:
    page = _letter("[FULL NAME]", "[JOB TITLE], [START] - [END]", seal=True)
    out = io.BytesIO()
    page.save(out, "PNG")
    return SyntheticImage("letter_template", out.getvalue(), "image/png")


def _xmp(saved: datetime) -> bytes:
    when = f"{saved:%Y-%m-%dT%H:%M:%S}+02:00"
    return (
        '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
        'xmlns:xmpMM="http://ns.adobe.com/xap/1.0/mm/" '
        'xmlns:stEvt="http://ns.adobe.com/xap/1.0/sType/ResourceEvent#" '
        f'xmp:CreatorTool="{PHOTOSHOP}"><xmpMM:History><rdf:Seq>'
        f'<rdf:li stEvt:action="saved" stEvt:when="{when}" stEvt:softwareAgent="{PHOTOSHOP}"/>'
        "</rdf:Seq></xmpMM:History></rdf:Description></rdf:RDF></x:xmpmeta>"
        '<?xpacket end="w"?>'
    ).encode()


IMAGES: dict[str, Callable[[datetime], SyntheticImage]] = {
    "diploma": diploma,
    "warehouse": lambda _: warehouse(),
    "letter": letter,
    "letter_template": lambda _: letter_template(),
}


def image(name: str, now: datetime) -> SyntheticImage:
    try:
        return IMAGES[name](now)
    except KeyError:
        raise KeyError(f"no synthetic image {name!r}") from None
