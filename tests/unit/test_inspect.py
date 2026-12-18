import io
import struct
from datetime import UTC, datetime

import pytest
from PIL import Image, PngImagePlugin

from tests.pictures import encoded, jpeg, scene, thumbnail_of, xmp_packet
from vetlab.core.imagehash import hamming
from vetlab.core.images import THUMBNAIL_CHANGED_PERCENT, assess
from vetlab.errors import InvalidInputError
from vetlab.imaging import inspect as inspector
from vetlab.imaging.countries import country_index
from vetlab.imaging.inspect import LocalInspector, inspect_image
from vetlab.synthetic import images as synthetic
from vetlab.synthetic.exif import Tag, ascii_tag, rational_tag

HOSTILE = frozenset({"RU", "BY", "IR", "KP"})


def picture(png: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(png))
    image.load()
    return image


def test_camera_metadata_dates_and_position_are_read() -> None:
    data = jpeg(
        make="samsung",
        model="SM-S918B",
        software="S918BXXU3BWK1",
        taken="2025:03:14 10:22:31",
        offset="+03:00",
        gps=(50.5958, 36.5873),
    )
    facts = LocalInspector().inspect(data).facts
    assert (facts.format, facts.width, facts.height, facts.has_exif) == ("JPEG", 320, 240, True)
    assert (facts.camera_make, facts.camera_model) == ("samsung", "SM-S918B")
    assert facts.software == "S918BXXU3BWK1"
    assert (facts.taken_at, facts.modified_at, facts.offset) == (
        "2025:03:14 10:22:31",
        "2025:03:14 10:22:31",
        "+03:00",
    )
    assert facts.gps is not None
    assert facts.gps.point.lat == pytest.approx(50.5958, abs=1e-4)
    assert facts.gps.point.lon == pytest.approx(36.5873, abs=1e-4)
    assert facts.gps_note is None


@pytest.mark.parametrize(("lat", "lon"), [(-33.8688, 151.2093), (40.7128, -74.006)])
def test_southern_and_western_positions_are_negative(lat: float, lon: float) -> None:
    facts = inspect_image(jpeg(gps=(lat, lon))).facts
    assert facts.gps is not None
    assert facts.gps.point.lat == pytest.approx(lat, abs=1e-4)
    assert facts.gps.point.lon == pytest.approx(lon, abs=1e-4)


@pytest.mark.parametrize(
    ("ref", "altitude", "expected"),
    [
        (Tag(5, 1, 1, b"\x01"), (4305, 10), -430.5),  # below sea level, as a byte
        (Tag(5, 1, 1, b"\x00"), (4305, 10), 430.5),
        (Tag(5, 1, 1, b"\x00"), (1, 0), None),  # a zero denominator is no altitude
    ],
)
def test_altitude_follows_its_reference(
    ref: Tag, altitude: tuple[int, int], expected: float | None
) -> None:
    gps = [
        ascii_tag(1, "N"),
        rational_tag(2, (31, 1), (30, 1), (0, 1)),
        ascii_tag(3, "E"),
        rational_tag(4, (35, 1), (30, 1), (0, 1)),
        ref,
        rational_tag(6, altitude),
    ]
    facts = inspect_image(jpeg(gps=gps)).facts
    assert facts.gps is not None
    assert facts.gps.altitude_m == expected


def test_altitude_below_sea_level_is_negative() -> None:
    gps = [
        ascii_tag(1, "N"),
        rational_tag(2, (31, 1), (30, 1), (0, 1)),
        ascii_tag(3, "E"),
        rational_tag(4, (35, 1), (30, 1), (0, 1)),
        rational_tag(6, (4305, 10)),
    ]
    with_ref = [*gps, ascii_tag(5, "")]  # an empty ASCII tag: above sea level
    facts = inspect_image(jpeg(gps=with_ref)).facts
    assert facts.gps is not None
    assert facts.gps.altitude_m == 430.5


@pytest.mark.parametrize(
    ("tags", "note"),
    [
        ([ascii_tag(1, "N"), rational_tag(2, (0, 1), (0, 1), (0, 1)),
          ascii_tag(3, "E"), rational_tag(4, (0, 1), (0, 1), (0, 1))], "zero"),
        ([ascii_tag(1, "N"), rational_tag(2, (50, 1), (0, 1), (0, 1))], "incomplete"),
        ([ascii_tag(1, "X"), rational_tag(2, (50, 1), (0, 1), (0, 1)),
          ascii_tag(3, "E"), rational_tag(4, (30, 1), (0, 1), (0, 1))], "incomplete"),
        ([ascii_tag(1, "N"), rational_tag(2, (50, 1), (75, 1), (0, 1)),
          ascii_tag(3, "E"), rational_tag(4, (30, 1), (0, 1), (0, 1))], "incomplete"),
        ([ascii_tag(1, "N"), rational_tag(2, (50, 0), (0, 1), (0, 1)),
          ascii_tag(3, "E"), rational_tag(4, (30, 1), (0, 1), (0, 1))], "incomplete"),
        ([ascii_tag(1, "N"), rational_tag(2, (95, 1), (0, 1), (0, 1)),
          ascii_tag(3, "E"), rational_tag(4, (30, 1), (0, 1), (0, 1))], "out_of_range"),
    ],
)  # fmt: skip
def test_gps_fields_that_are_no_position_say_why(tags: list[object], note: str) -> None:
    facts = inspect_image(jpeg(gps=tags)).facts  # type: ignore[arg-type]
    assert facts.gps is None
    assert facts.gps_note == note


def test_a_gps_block_without_a_position_says_nothing() -> None:
    facts = inspect_image(jpeg(gps=[ascii_tag(29, "2026:03:01")])).facts
    assert (facts.gps, facts.gps_note) == (None, None)


def test_the_orientation_tag_is_applied_to_what_is_shown_and_hashed() -> None:
    upright = scene((300, 200), mark=3)
    stored = upright.transpose(Image.Transpose.ROTATE_90)  # what a phone held sideways writes
    report = inspect_image(jpeg(stored, orientation=6))
    assert report.facts.orientation == 6
    assert (report.facts.width, report.facts.height) == (200, 300)  # as stored
    assert picture(report.preview_png).size == (300, 200)  # as shown
    plain = inspect_image(jpeg(upright))
    assert hamming(report.fingerprint.perceptual, plain.fingerprint.perceptual) <= 2


def test_a_faithful_thumbnail_matches_and_an_edited_image_does_not() -> None:
    original = scene((640, 480))
    faithful = inspect_image(jpeg(original, thumbnail=thumbnail_of(original)))
    assert faithful.thumbnail is not None
    assert faithful.thumbnail.changed_percent < 1
    assert faithful.thumbnail_png is not None
    edited = scene((640, 480), mark=4)  # lines added after the thumbnail was made
    report = inspect_image(jpeg(edited, thumbnail=thumbnail_of(original)))
    assert report.thumbnail is not None
    assert report.thumbnail.changed_percent >= THUMBNAIL_CHANGED_PERCENT


def test_black_bars_around_a_thumbnail_are_trimmed_before_comparing() -> None:
    wide = scene((640, 360))
    small = wide.copy()
    small.thumbnail((160, 160))
    letterboxed = Image.new("RGB", (160, 120), (0, 0, 0))
    letterboxed.paste(small, (0, (120 - small.height) // 2))
    report = inspect_image(jpeg(wide, thumbnail=encoded(letterboxed, quality=90)))
    assert report.thumbnail is not None
    assert report.thumbnail.changed_percent < THUMBNAIL_CHANGED_PERCENT


def test_a_thumbnail_of_another_shape_is_not_compared() -> None:
    other_shape = encoded(scene((160, 160)), quality=90)
    report = inspect_image(jpeg(scene((640, 360)), thumbnail=other_shape))
    assert report.thumbnail is None
    assert report.thumbnail_png is not None  # still shown


@pytest.mark.parametrize(
    "thumbnail",
    [
        b"\xff\xd8\xff" + b"\x00" * 200,  # starts like a JPEG and is not one
        b"GIF89a" + b"\x00" * 200,  # not a JPEG at all
        encoded(scene((20, 15)), quality=90),  # too small to compare
        encoded(Image.new("RGB", (8, 8), (0, 0, 0)), quality=90),  # all black: nothing left
    ],
)
def test_a_broken_or_useless_thumbnail_says_nothing(thumbnail: bytes) -> None:
    report = inspect_image(jpeg(thumbnail=thumbnail))
    assert report.thumbnail is None


def test_xmp_names_the_editor_and_its_history() -> None:
    xmp = xmp_packet("Adobe Photoshop 25.0", ["Adobe Photoshop 24.1", "Adobe Photoshop 25.0"])
    facts = inspect_image(jpeg(xmp=xmp)).facts
    assert facts.creator_tool == "Adobe Photoshop 25.0"
    assert facts.history == ("Adobe Photoshop 24.1", "Adobe Photoshop 25.0")


def test_xmp_with_entities_is_ignored() -> None:
    evil = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]>'
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/">&a;</x:xmpmeta>'
    )
    facts = inspect_image(encoded(scene(), xmp=evil)).facts
    assert (facts.creator_tool, facts.history) == (None, ())


def test_a_damaged_exif_block_is_noted_and_the_pixels_still_analysed() -> None:
    damaged = b"Exif\x00\x00II*\x00" + struct.pack("<I", 9999)
    report = inspect_image(encoded(scene(), exif=damaged))
    assert report.facts.decoder_notes
    assert "Corrupt EXIF" in report.facts.decoder_notes[0]
    assert "  " not in report.facts.decoder_notes[0]
    assert picture(report.preview_png).size == (320, 240)


def test_exif_that_cannot_be_parsed_is_noted(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(self: Image.Image) -> object:
        raise struct.error("unpack requires a buffer of 12 bytes")

    monkeypatch.setattr(Image.Image, "getexif", broken)
    report = inspect_image(jpeg(gps=(50.0, 30.0)))
    assert report.facts.decoder_notes == ("EXIF unreadable: unpack requires a buffer of 12 bytes",)
    assert (report.facts.camera_make, report.facts.gps) == (None, None)


@pytest.mark.parametrize(
    ("raw", "at"),
    [
        (b"", (0, 10)),
        (b"Exif\x00\x00" + b"\xff\xd8" + b"\x00" * 20, None),
        (b"Exif\x00\x00" + b"\xff\xd8" + b"\x00" * 20, ("0", 10)),
        (b"Exif\x00\x00" + b"\xff\xd8" + b"\x00" * 20, (0, 0)),
        (b"Exif\x00\x00" + b"\xff\xd8" + b"\x00" * 20, (-1, 10)),
        (b"Exif\x00\x00" + b"\xff\xd8" + b"\x00" * 20, (10, 30)),
        (b"Exif\x00\x00" + b"\x00" * 22, (0, 10)),
    ],
)
def test_thumbnail_offsets_outside_the_exif_block_are_ignored(
    raw: bytes, at: tuple[object, object] | None
) -> None:
    assert inspector._thumbnail_bytes(raw, at) is None


def test_a_thumbnail_slice_is_taken_relative_to_the_tiff_header() -> None:
    raw = b"Exif\x00\x00" + b"II*\x00" + b"\xff\xd8\xff\xe0rest"
    assert inspector._thumbnail_bytes(raw, (4, 6)) == b"\xff\xd8\xff\xe0re"


def test_a_thumbnail_with_little_content_is_not_compared() -> None:
    mostly_black = Image.new("RGB", (160, 120), (0, 0, 0))
    mostly_black.paste((255, 255, 255), (70, 50, 90, 70))  # a 20x20 patch survives trimming
    report = inspect_image(jpeg(scene((640, 480)), thumbnail=encoded(mostly_black, quality=95)))
    assert report.thumbnail is None


def test_metadata_text_is_cleaned_and_bounded() -> None:
    assert inspector._text(b"Canon\x00\x00") == "Canon"
    assert inspector._text("  \x07Nikon\n ") == "Nikon"
    assert inspector._text("x" * 300) == "x" * 200
    assert inspector._text(42) is None
    assert inspector._text("\x00") is None


def test_xmp_search_stops_at_depth_and_count() -> None:
    deep: dict[str, object] = {"CreatorTool": "too deep"}
    for _ in range(20):
        deep = {"level": deep}
    found: list[str] = []
    inspector._collect(deep, "CreatorTool", found)
    assert found == []
    many = {"li": [{"softwareAgent": f"tool {n}"} for n in range(80)]}
    inspector._collect(many, "softwareAgent", found)
    assert len(found) == 50


def test_png_text_names_the_software() -> None:
    info = PngImagePlugin.PngInfo()
    info.add_text("Software", "gnome-screenshot")
    facts = inspect_image(encoded(scene(), "PNG", pnginfo=info)).facts
    assert facts.software == "gnome-screenshot"
    assert not facts.has_exif


def test_transparency_is_shown_over_white() -> None:
    clear = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    assert picture(inspect_image(encoded(clear, "PNG")).preview_png).getpixel((1, 1)) == (
        255,
        255,
        255,
    )


@pytest.mark.parametrize(
    ("kind", "options"),
    [("WEBP", {}), ("TIFF", {}), ("GIF", {}), ("PNG", {})],
)
def test_the_accepted_formats_decode(kind: str, options: dict[str, object]) -> None:
    report = inspect_image(encoded(scene(), kind, **options))
    assert report.facts.format == kind
    assert picture(report.preview_png).format == "PNG"


def test_an_animation_is_judged_by_its_first_frame() -> None:
    frames = [scene(mark=index) for index in range(3)]
    out = io.BytesIO()
    frames[0].save(out, "GIF", save_all=True, append_images=frames[1:])
    first = inspect_image(encoded(frames[0], "GIF"))
    assert inspect_image(out.getvalue()).fingerprint == first.fingerprint


def test_large_images_are_previewed_within_900_pixels() -> None:
    preview = picture(inspect_image(jpeg(scene((2400, 1200)))).preview_png)
    assert preview.size == (900, 450)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "between 1 byte"),
        (b"not an image", "accepted formats"),
        (encoded(scene(), "BMP"), "accepted formats"),
        (jpeg()[:2000], "could not be decoded"),
        (encoded(Image.new("1", (20_001, 1)), "PNG"), "pixels a side"),
        (encoded(Image.new("1", (8000, 8000)), "PNG"), "megapixels"),
        (encoded(Image.new("I;16", (50, 50)), "PNG"), "I;16 pixels are not supported"),
    ],
)
def test_files_that_cannot_be_analysed_are_refused(data: bytes, message: str) -> None:
    with pytest.raises(InvalidInputError, match=message):
        inspect_image(data)


def test_a_truncated_file_is_refused_even_where_pillow_was_told_to_load_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import weasyprint  # noqa: F401 - it switches truncated loading on when imported
    from PIL import ImageFile

    monkeypatch.setattr(ImageFile, "LOAD_TRUNCATED_IMAGES", True)
    with pytest.raises(InvalidInputError, match="could not be decoded"):
        inspect_image(jpeg()[:2000])
    assert ImageFile.LOAD_TRUNCATED_IMAGES is True  # put back for the rest of the process


def test_a_file_over_the_size_limit_is_refused_before_decoding() -> None:
    with pytest.raises(InvalidInputError, match="between 1 byte"):
        inspect_image(b"\xff\xd8\xff" + b"\x00" * (20 * 1024 * 1024))


def test_a_decompression_bomb_is_refused() -> None:
    # Pillow warns above 89 megapixels; the header alone says 100.
    bomb = Image.new("1", (10_000, 10_000))
    with pytest.raises(InvalidInputError, match=r"too many pixels|megapixels"):
        inspect_image(encoded(bomb, "PNG"))


NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def signals(name: str) -> dict[str, dict[str, object]]:
    report = inspect_image(synthetic.image(name, NOW).data)
    place = country_index().locate(report.facts.gps.point) if report.facts.gps else None
    found = assess(report.facts, place=place, hostile_states=HOSTILE, thumbnail=report.thumbnail)
    return {s.code.value: dict(s.values) for s in found}


def test_the_demo_diploma_raises_nothing() -> None:
    assert signals("diploma") == {
        "location": {
            "lat": 49.9935,
            "lon": 36.2304,
            "country": "UA",
            "nearby": "",
            "on_coast": False,
        }
    }


def test_the_demo_warehouse_was_photographed_in_russia() -> None:
    found = signals("warehouse")
    assert found["hostile_state_location"] == {"country": "RU"}


def test_the_demo_letter_shows_every_sign_of_an_edit() -> None:
    found = signals("letter")
    assert set(found) == {"editing_software", "modified_after_taken", "thumbnail_differs"}
    assert found["modified_after_taken"]["taken"] == "2024-11-02 15:40:11"


def test_the_demo_letter_is_close_to_the_template_and_far_from_the_rest() -> None:
    hashes = {
        name: inspect_image(synthetic.image(name, NOW).data).fingerprint.perceptual
        for name in ("diploma", "warehouse", "letter", "letter_template")
    }
    assert hamming(hashes["letter"], hashes["letter_template"]) <= 4
    assert hamming(hashes["letter"], hashes["diploma"]) > 20
    assert hamming(hashes["letter"], hashes["warehouse"]) > 20


def test_unknown_synthetic_images_are_named() -> None:
    with pytest.raises(KeyError, match="no synthetic image 'cat'"):
        synthetic.image("cat", NOW)
