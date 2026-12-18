"""Reading an image file that nobody here made: decoding it within limits and reporting
what it says about itself.

Image decoders have a long record of security bugs, so in the compose stack this runs in
the capture service's container, beside the browser, with no database and no evidence
store. The API keeps the original bytes as evidence without decoding them; it shows the
preview this produces, which is a fresh PNG encoded here from the decoded pixels.

Limits: 20 MB, 50 megapixels, 20,000 pixels a side, and five formats (JPEG, PNG, WebP,
GIF, TIFF), each opened by its own decoder only. Anything else is refused before decoding.
"""

import io
import math
import struct
import threading
import warnings
from collections.abc import Mapping
from dataclasses import dataclass

from PIL import ExifTags, Image, ImageFile, UnidentifiedImageError

from vetlab.core.geo import Coordinates
from vetlab.core.imagehash import (
    AVERAGE_SIZE,
    DIFFERENCE_SIZE,
    PERCEPTUAL_SIZE,
    average_hash,
    changed_blocks,
    difference_hash,
    hamming,
    perceptual_hash,
)
from vetlab.core.images import (
    FORMATS,
    MAX_IMAGE_BYTES,
    Fingerprint,
    Gps,
    ImageFacts,
    ImageReport,
    ThumbnailCheck,
)
from vetlab.errors import InvalidInputError

MAX_PIXELS = 50_000_000
MAX_SIDE = 20_000
PREVIEW_SIDE = 900
MAX_THUMBNAIL_BYTES = 64 * 1024  # an APP1 segment, which holds it, is at most 64 KB
MAX_TEXT = 200
_MIN_THUMBNAIL_SIDE = 32
_ASPECT_TOLERANCE = 0.06
# What Pillow's decoders raise on malformed or hostile files.
_DECODE_ERRORS = (
    OSError,
    SyntaxError,
    ValueError,
    EOFError,
    IndexError,
    KeyError,
    TypeError,
    ZeroDivisionError,
    struct.error,
    Image.DecompressionBombError,
)
_MODES = frozenset({"1", "L", "LA", "P", "PA", "RGB", "RGBA", "RGBX", "CMYK", "YCbCr", "La"})
_ORIENTATIONS = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}
_MAKE, _MODEL, _ORIENTATION, _SOFTWARE, _DATETIME = 0x010F, 0x0110, 0x0112, 0x0131, 0x0132
_DATETIME_ORIGINAL, _DATETIME_DIGITIZED, _OFFSET_ORIGINAL = 0x9003, 0x9004, 0x9011
_THUMBNAIL_OFFSET, _THUMBNAIL_LENGTH = 0x0201, 0x0202
_ONE_AT_A_TIME = threading.Lock()


class LocalInspector:
    """The Inspector that decodes in this process."""

    def inspect(self, data: bytes) -> ImageReport:
        return inspect_image(data)


def inspect_image(data: bytes) -> ImageReport:
    """One image at a time per process: decoding is memory-hungry, and the warnings filter
    this changes is global."""
    if not 0 < len(data) <= MAX_IMAGE_BYTES:
        raise InvalidInputError(f"an image must be between 1 byte and {MAX_IMAGE_BYTES} bytes")
    with _ONE_AT_A_TIME:
        # WeasyPrint switches on loading truncated images for the whole process when it is
        # imported; a truncated file is refused here wherever this runs.
        lenient = ImageFile.LOAD_TRUNCATED_IMAGES
        ImageFile.LOAD_TRUNCATED_IMAGES = False
        try:
            return _inspect(data)
        finally:
            ImageFile.LOAD_TRUNCATED_IMAGES = lenient


def _inspect(data: bytes) -> ImageReport:
    # Decoders warn about damage they work around; those warnings go into the report.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            # Read from memory, so there is no file to close; pixels are not copied.
            stored = _open(data)
            # MPO is the JPEG some cameras write with a second picture inside it.
            image_format = "JPEG" if stored.format == "MPO" else stored.format or ""
            metadata = _Metadata.read(stored)
            _first_frame(stored)
            thumbnail = _thumbnail(metadata.raw_exif, metadata.thumbnail_at)
        except _DECODE_ERRORS as error:
            raise InvalidInputError(f"the image could not be decoded: {_reason(error)}") from error
    notes = tuple(dict.fromkeys(_reason(w.message) for w in caught))[:5]
    displayed = _flatten(_oriented(stored, metadata.orientation))
    shown_thumbnail = (
        _flatten(_oriented(thumbnail, metadata.orientation)) if thumbnail is not None else None
    )
    return ImageReport(
        facts=metadata.facts(image_format, stored.size, (*metadata.notes, *notes)),
        fingerprint=fingerprint(displayed),
        thumbnail=_compare(stored, thumbnail) if thumbnail is not None else None,
        preview_png=_png(displayed, PREVIEW_SIDE),
        thumbnail_png=_png(shown_thumbnail, PREVIEW_SIDE) if shown_thumbnail else None,
    )


def fingerprint(image: Image.Image) -> Fingerprint:
    gray = image.convert("L")
    return Fingerprint(
        average_hash(_pixels(gray, AVERAGE_SIZE)),
        difference_hash(_pixels(gray, DIFFERENCE_SIZE)),
        perceptual_hash(_pixels(gray, PERCEPTUAL_SIZE)),
    )


def _open(data: bytes) -> Image.Image:
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            image = Image.open(io.BytesIO(data), formats=list(FORMATS))
        except UnidentifiedImageError as error:
            raise InvalidInputError(
                f"not an image in one of the accepted formats: {', '.join(FORMATS)}"
            ) from error
        except Image.DecompressionBombWarning as error:
            raise InvalidInputError("the image has too many pixels") from error
    width, height = image.size
    if width < 1 or height < 1 or max(width, height) > MAX_SIDE or width * height > MAX_PIXELS:
        image.close()
        raise InvalidInputError(
            f"the image is {width}x{height}; at most {MAX_SIDE} pixels a side "
            f"and {MAX_PIXELS // 1_000_000} megapixels are accepted"
        )
    if image.mode not in _MODES:
        image.close()
        raise InvalidInputError(f"images with {image.mode} pixels are not supported")
    return image


def _first_frame(image: Image.Image) -> None:
    image.seek(0)
    image.load()


def _oriented(image: Image.Image, orientation: int | None) -> Image.Image:
    method = _ORIENTATIONS.get(orientation or 1)
    return image.transpose(method) if method is not None else image


def _flatten(image: Image.Image) -> Image.Image:
    """RGB, with any transparency laid over white as a page would show it. An RGB image is
    returned as it is: a 50-megapixel copy costs 150 MB."""
    if image.mode in ("RGBA", "LA", "La", "PA") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(background, rgba).convert("RGB")
    return image if image.mode == "RGB" else image.convert("RGB")


def _pixels(gray: Image.Image, size: tuple[int, int]) -> list[bytes]:
    small = gray.resize(size, Image.Resampling.LANCZOS, reducing_gap=3.0)
    data, width = small.tobytes(), size[0]
    return [data[i : i + width] for i in range(0, len(data), width)]


def _png(image: Image.Image, side: int) -> bytes:
    scale = min(1.0, side / max(image.size))
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    small = image.resize(size, Image.Resampling.LANCZOS, reducing_gap=3.0)
    out = io.BytesIO()
    small.save(out, "PNG")
    return out.getvalue()


@dataclass(frozen=True)
class _Metadata:
    tags: Mapping[int, object]
    exif: Mapping[int, object]
    gps: Mapping[int, object]
    raw_exif: bytes
    thumbnail_at: tuple[object, object] | None
    software_text: str | None
    creator_tool: str | None
    history: tuple[str, ...]
    notes: tuple[str, ...]

    @classmethod
    def read(cls, image: Image.Image) -> "_Metadata":
        """Metadata is read leniently: a damaged EXIF block is noted, and the pixels are
        still analysed."""
        raw = image.info.get("exif", b"")
        creator, history = _xmp(image)
        empty: dict[int, object] = {}
        try:
            exif = image.getexif()
            tags = dict(exif)
            ifds = [dict(exif.get_ifd(ifd)) for ifd in (ExifTags.IFD.Exif, ExifTags.IFD.GPSInfo)]
            ifd1 = exif.get_ifd(ExifTags.IFD.IFD1)
        except _DECODE_ERRORS as error:
            tags, ifds, ifd1 = empty, [empty, empty], empty
            notes: tuple[str, ...] = (f"EXIF unreadable: {_reason(error)}",)
        else:
            notes = ()
        offset, length = ifd1.get(_THUMBNAIL_OFFSET), ifd1.get(_THUMBNAIL_LENGTH)
        return cls(
            tags=tags,
            exif=ifds[0],
            gps=ifds[1],
            raw_exif=raw if isinstance(raw, bytes) else b"",
            thumbnail_at=(offset, length) if offset is not None else None,
            software_text=_text(image.info.get("Software")),
            creator_tool=creator,
            history=history,
            notes=notes,
        )

    @property
    def orientation(self) -> int | None:
        value = self.tags.get(_ORIENTATION)
        return value if isinstance(value, int) and 1 <= value <= 8 else None

    def facts(self, image_format: str, size: tuple[int, int], notes: tuple[str, ...]) -> ImageFacts:
        gps, gps_note = _gps(self.gps)
        taken = _text(self.exif.get(_DATETIME_ORIGINAL)) or _text(
            self.exif.get(_DATETIME_DIGITIZED)
        )
        known = (_MAKE, _MODEL, _SOFTWARE, _DATETIME, _ORIENTATION)
        return ImageFacts(
            format=image_format,
            width=size[0],
            height=size[1],
            has_exif=bool(self.raw_exif or self.exif or self.gps)
            or any(tag in self.tags for tag in known),
            camera_make=_text(self.tags.get(_MAKE)),
            camera_model=_text(self.tags.get(_MODEL)),
            software=_text(self.tags.get(_SOFTWARE)) or self.software_text,
            taken_at=taken,
            modified_at=_text(self.tags.get(_DATETIME)),
            offset=_text(self.exif.get(_OFFSET_ORIGINAL)),
            orientation=self.orientation,
            gps=gps,
            gps_note=gps_note,
            creator_tool=self.creator_tool,
            history=self.history,
            decoder_notes=notes,
        )


def _text(value: object) -> str | None:
    if isinstance(value, bytes):
        value = value.decode("latin-1")
    if not isinstance(value, str):
        return None
    cleaned = "".join(c for c in value if c.isprintable()).strip()
    return cleaned[:MAX_TEXT] or None


def _gps(tags: Mapping[int, object]) -> tuple[Gps | None, str | None]:
    """The position, or why the GPS fields that are there do not make one."""
    lat_ref, lon_ref = _text(tags.get(1)), _text(tags.get(3))
    lat, lon = _degrees(tags.get(2)), _degrees(tags.get(4))
    if not any(key in tags for key in (1, 2, 3, 4)):
        return None, None
    if lat is None or lon is None or lat_ref not in ("N", "S") or lon_ref not in ("E", "W"):
        return None, "incomplete"
    lat, lon = (-lat if lat_ref == "S" else lat), (-lon if lon_ref == "W" else lon)
    if lat == 0 and lon == 0:
        return None, "zero"  # what a phone writes when it had no fix
    try:
        point = Coordinates(lat, lon)
    except InvalidInputError:
        return None, "out_of_range"
    return Gps(point, _altitude(tags.get(5), tags.get(6))), None


def _degrees(value: object) -> float | None:
    parts = value if isinstance(value, tuple) else (value,)
    try:
        numbers = [float(part) for part in parts]  # EXIF rationals convert to float
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if not 1 <= len(numbers) <= 3 or not all(math.isfinite(n) and n >= 0 for n in numbers):
        return None
    if any(n >= 60 for n in numbers[1:]):
        return None
    return sum(n / 60**i for i, n in enumerate(numbers))


def _altitude(ref: object, value: object) -> float | None:
    try:
        metres = float(value)  # type: ignore[arg-type]  # a rational
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if not math.isfinite(metres):
        return None
    return round(-metres if ref in (1, b"\x01") else metres, 1)


def _xmp(image: Image.Image) -> tuple[str | None, tuple[str, ...]]:
    try:
        document = image.getxmp()
    except (ValueError, SyntaxError):  # defusedxml refuses entities; broken XML
        return None, ()
    tools: list[str] = []
    agents: list[str] = []
    _collect(document, "CreatorTool", tools)
    _collect(document, "softwareAgent", agents)
    history = tuple(dict.fromkeys(a for a in (_text(x) for x in agents) if a))
    return (_text(tools[0]) if tools else None), history[:20]


def _collect(node: object, key: str, found: list[str], depth: int = 0) -> None:
    if depth > 12 or len(found) >= 50:
        return
    if isinstance(node, dict):
        for name, value in node.items():
            if name == key and isinstance(value, str):
                found.append(value)
            else:
                _collect(value, key, found, depth + 1)
    elif isinstance(node, list | tuple):
        for item in node:
            _collect(item, key, found, depth + 1)


def _thumbnail_bytes(raw_exif: bytes, at: tuple[object, object] | None) -> bytes | None:
    """The JPEG thumbnail's bytes, sliced out of the EXIF block by IFD1's offset and length."""
    if at is None or not raw_exif:
        return None
    offset, length = at
    if not isinstance(offset, int) or not isinstance(length, int):
        return None
    tiff = raw_exif[6:] if raw_exif.startswith(b"Exif\x00\x00") else raw_exif
    if not (0 < length <= MAX_THUMBNAIL_BYTES and offset >= 0 and offset + length <= len(tiff)):
        return None
    data = tiff[offset : offset + length]
    return data if data.startswith(b"\xff\xd8") else None


def _thumbnail(raw_exif: bytes, at: tuple[object, object] | None) -> Image.Image | None:
    """The thumbnail decoded within limits of its own, if there is a usable one."""
    data = _thumbnail_bytes(raw_exif, at)
    if data is None:
        return None
    try:
        with Image.open(io.BytesIO(data), formats=["JPEG"]) as thumbnail:
            if max(thumbnail.size) > 1024 or min(thumbnail.size) < _MIN_THUMBNAIL_SIDE:
                return None
            thumbnail.load()
            return thumbnail.copy()
    except _DECODE_ERRORS:
        return None  # a broken thumbnail says nothing either way


def _compare(stored: Image.Image, thumbnail: Image.Image) -> ThumbnailCheck | None:
    """The thumbnail against the image, both as stored (before the orientation tag is
    applied, which is how cameras write both). Black bars that cameras add to fit a
    thumbnail to 4:3 are trimmed first; when the shapes still disagree, nothing is said."""
    small = _trim(thumbnail.convert("L"))
    if small is None or min(small.size) < _MIN_THUMBNAIL_SIDE:
        return None
    width, height = small.size
    ratio = (stored.width / stored.height) / (width / height)
    if abs(math.log(ratio)) > _ASPECT_TOLERANCE:
        return None
    big = _flatten(stored).convert("L").resize((width, height), Image.Resampling.BOX)
    a, b = _rows(small), _rows(big)
    return ThumbnailCheck(
        changed_percent=round(changed_blocks(a, b), 2),
        distance=hamming(
            difference_hash(_pixels(small, DIFFERENCE_SIZE)),
            difference_hash(_pixels(big, DIFFERENCE_SIZE)),
        ),
    )


def _trim(gray: Image.Image) -> Image.Image | None:
    box = gray.point(lambda v: 255 if v > 16 else 0).getbbox()
    return gray.crop(box) if box else None


def _rows(gray: Image.Image) -> list[bytes]:
    data, width = gray.tobytes(), gray.width
    return [data[i : i + width] for i in range(0, len(data), width)]


def _reason(error: Warning | Exception | str) -> str:
    text = str(error).strip()
    first = " ".join(text.splitlines()[0].split()) if text else type(error).__name__
    return first[:200]
