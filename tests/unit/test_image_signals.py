from datetime import datetime

import pytest

from vetlab.core.geo import Coordinates, Place
from vetlab.core.images import (
    Depicts,
    Fingerprint,
    Gps,
    ImageFacts,
    Known,
    Provenance,
    SignalCode,
    ThumbnailCheck,
    assess,
    editing_software,
    exif_time,
    reverse_search_links,
    reverse_search_withheld,
    similar,
    sniff_format,
)
from vetlab.errors import InvalidInputError

HOSTILE = frozenset({"RU", "BY", "IR", "KP"})
CAMERA = ImageFacts("JPEG", 640, 480, True, "Canon", "EOS 250D", taken_at="2026:03:01 12:00:00")


def codes(facts: ImageFacts, place: Place | None = None, **kwargs: object) -> list[SignalCode]:
    found = assess(
        facts,
        place=place,
        hostile_states=HOSTILE,
        thumbnail=kwargs.get("thumbnail"),  # type: ignore[arg-type]
    )
    return [signal.code for signal in found]


def test_a_plain_camera_photo_raises_nothing() -> None:
    assert codes(CAMERA) == []


def test_missing_camera_metadata_is_described_not_alarmed() -> None:
    (signal,) = assess(
        ImageFacts("PNG", 10, 10), place=None, hostile_states=HOSTILE, thumbnail=None
    )
    assert signal.code is SignalCode.NO_CAMERA_METADATA
    assert signal.values == {"format": "PNG"}
    assert not signal.warning


@pytest.mark.parametrize(
    "facts",
    [
        ImageFacts("JPEG", 1, 1, software="Adobe Photoshop 25.0 (Windows)"),
        ImageFacts("JPEG", 1, 1, software="GIMP 2.10.36"),
        ImageFacts("JPEG", 1, 1, creator_tool="Canva"),
        ImageFacts("JPEG", 1, 1, software="Camera firmware 1.2", history=("PicsArt 22",)),
    ],
)
def test_image_editors_are_recognised_wherever_the_file_names_them(facts: ImageFacts) -> None:
    assert SignalCode.EDITING_SOFTWARE in codes(facts)
    assert editing_software(facts) is not None


def test_ordinary_software_is_not_an_editor() -> None:
    facts = ImageFacts("JPEG", 1, 1, software="HDR+ 1.0.540104767zd", creator_tool="Windows")
    assert editing_software(facts) is None


@pytest.mark.parametrize(
    ("modified", "flagged"),
    [
        ("2026:03:01 12:00:00", False),
        ("2026:03:01 12:00:59", False),  # within the minute a camera may take to write
        ("2026:03:01 12:01:01", True),
        ("2026:04:01 09:00:00", True),
        ("2026:02:28 12:00:00", False),  # earlier: an odd clock, not an edit
        ("not a date", False),
        ("2026:13:45 25:61:61", False),
    ],
)
def test_a_file_changed_after_it_was_taken_is_flagged(modified: str, flagged: bool) -> None:
    facts = ImageFacts("JPEG", 1, 1, taken_at="2026:03:01 12:00:00", modified_at=modified)
    assert (SignalCode.MODIFIED_AFTER_TAKEN in codes(facts)) is flagged


def test_exif_times_are_read_as_cameras_write_them() -> None:
    assert exif_time("2024:11:02 15:40:11") == datetime(2024, 11, 2, 15, 40, 11)  # noqa: DTZ001
    assert exif_time("2024:11:02 15:40:11.123") == datetime(2024, 11, 2, 15, 40, 11)  # noqa: DTZ001
    assert exif_time("    :  :     :  :  ") is None
    assert exif_time(None) is None


@pytest.mark.parametrize(("percent", "flagged"), [(0.0, False), (1.9, False), (2.0, True)])
def test_a_thumbnail_that_differs_is_flagged(percent: float, flagged: bool) -> None:
    check = ThumbnailCheck(changed_percent=percent, distance=3)
    assert (SignalCode.THUMBNAIL_DIFFERS in codes(CAMERA, thumbnail=check)) is flagged


def located(lat: float, lon: float) -> ImageFacts:
    return ImageFacts("JPEG", 1, 1, True, "Canon", "X", gps=Gps(Coordinates(lat, lon)))


def test_a_position_in_a_hostile_state_is_flagged() -> None:
    signals = assess(
        located(50.6, 36.6),
        place=Place("RU", frozenset()),
        hostile_states=HOSTILE,
        thumbnail=None,
    )
    assert [s.code for s in signals] == [
        SignalCode.LOCATION,
        SignalCode.HOSTILE_STATE_LOCATION,
    ]
    assert signals[0].values["country"] == "RU"
    assert signals[1].warning


def test_a_position_near_a_hostile_state_is_flagged_as_near() -> None:
    signals = assess(
        located(50.29, 36.94),
        place=Place("UA", frozenset({"RU", "PL"})),
        hostile_states=HOSTILE,
        thumbnail=None,
    )
    assert [s.code for s in signals] == [SignalCode.LOCATION, SignalCode.NEAR_HOSTILE_STATE]
    assert signals[0].values["nearby"] == "PL,RU"
    assert signals[1].values == {"country": "UA", "nearby": "RU"}


def test_a_position_at_sea_has_no_country() -> None:
    (signal,) = assess(
        located(43.0, 34.0), place=Place(None, frozenset()), hostile_states=HOSTILE, thumbnail=None
    )
    assert signal.values["country"] == ""


def test_unusable_gps_fields_are_reported_instead_of_a_position() -> None:
    facts = ImageFacts("JPEG", 1, 1, True, "Canon", "X", gps_note="zero")
    assert codes(facts) == [SignalCode.GPS_UNUSABLE]


def known(ref: str, perceptual: int) -> Known:
    return Known(ref, f"image {ref}", Fingerprint(0, 0, perceptual))


def test_similar_images_are_found_closest_first_within_the_distance() -> None:
    fingerprint = Fingerprint(0, 0, 0)
    found = similar(
        fingerprint,
        [known("far", (1 << 11) - 1), known("near", 0b111), known("same", 0), known("edge", 1023)],
    )
    assert [(k.ref, d) for k, d in found] == [("same", 0), ("near", 3), ("edge", 10)]


def test_matches_become_signals() -> None:
    signals = assess(
        CAMERA,
        place=None,
        hostile_states=HOSTILE,
        thumbnail=None,
        similar=[(known("a", 0), 2)],
        references=[(known("b", 0), 4)],
    )
    assert [(s.code, s.values["ref"], s.values["distance"]) for s in signals] == [
        (SignalCode.NEAR_DUPLICATE, "a", 2),
        (SignalCode.REFERENCE_MATCH, "b", 4),
    ]
    assert [s.warning for s in signals] == [False, True]


def test_reverse_search_links_ask_engines_to_fetch_a_public_image() -> None:
    url = "https://news.example/media/a b.jpg?x=1&y=2"
    links = reverse_search_links(Provenance.FOUND_ONLINE, Depicts.PLACE, url)
    assert [link.engine for link in links] == ["Google Lens", "Bing Visual Search", "TinEye"]
    for link in links:
        assert link.url.startswith("https://")
        assert "https%3A%2F%2Fnews.example%2Fmedia%2Fa%20b.jpg%3Fx%3D1%26y%3D2" in link.url
        assert "yandex" not in link.url
    assert reverse_search_withheld(Provenance.FOUND_ONLINE, Depicts.PLACE) is None


@pytest.mark.parametrize(
    ("provenance", "depicts", "why"),
    [
        (Provenance.SUBMITTED, Depicts.DOCUMENT, "not_public"),
        (Provenance.OTHER, Depicts.PLACE, "not_public"),
        (Provenance.FOUND_ONLINE, Depicts.PERSON, "person"),
        (Provenance.SUBMITTED, Depicts.PERSON, "person"),
    ],
)
def test_no_reverse_search_for_private_images_or_people(
    provenance: Provenance, depicts: Depicts, why: str
) -> None:
    assert reverse_search_links(provenance, depicts, "https://news.example/a.jpg") == ()
    assert reverse_search_withheld(provenance, depicts) == why


def test_no_reverse_search_without_an_address() -> None:
    assert reverse_search_links(Provenance.FOUND_ONLINE, Depicts.OBJECT, None) == ()


@pytest.mark.parametrize(
    ("start", "name"),
    [
        (b"\xff\xd8\xff\xe0", "JPEG"),
        (b"\x89PNG\r\n\x1a\n", "PNG"),
        (b"GIF87a", "GIF"),
        (b"GIF89a", "GIF"),
        (b"II*\x00", "TIFF"),
        (b"MM\x00*", "TIFF"),
        (b"RIFF\x10\x00\x00\x00WEBPVP8 ", "WEBP"),
    ],
)
def test_formats_are_told_by_their_first_bytes(start: bytes, name: str) -> None:
    assert sniff_format(start + b"\x00" * 8) == name


@pytest.mark.parametrize("data", [b"", b"%PDF-1.7", b"RIFF\x00\x00\x00\x00WAVE", b"<svg"])
def test_other_files_are_not_images(data: bytes) -> None:
    with pytest.raises(InvalidInputError, match="not an image"):
        sniff_format(data)
