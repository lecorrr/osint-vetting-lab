"""The Images section of a report, the image findings' wording, and `vetlab image`."""

import base64
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import SecretStr
from typer.testing import CliRunner

from tests.pictures import jpeg, scene
from tests.unit.test_reporting import report
from vetlab.cli import app
from vetlab.core.risk import Label
from vetlab.imaging.inspect import LocalInspector, inspect_image
from vetlab.reporting.model import ImageItem, ImageSignalItem
from vetlab.reporting.render import render_html, render_pdf
from vetlab.services import drafting
from vetlab.settings import Settings
from vetlab.sources.images import ImageDownloader
from vetlab.sources.imaging_client import RemoteImaging
from vetlab.wiring import wired

PREVIEW = base64.b64encode(inspect_image(jpeg()).preview_png).decode()
WHEN = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)


def image_item(**changes: object) -> ImageItem:
    item = ImageItem(
        file_name="letter.jpg",
        provenance="found_online",
        depicts="place",
        note="Склад компанії",
        source_url="https://news.example/media/a.jpg",
        hit_title="Supplier with a Russian co-founder",
        format="JPEG",
        width=1600,
        height=1200,
        size_bytes=134_458,
        facts=[("camera", "samsung SM-S918B"), ("country", Label("Росія", "Russia"))],
        map_url="https://www.openstreetmap.org/?mlat=50.595800&mlon=36.587300",
        signals=[
            ImageSignalItem(
                "location",
                {"country": "RU", "country_uk": "Росія", "country_en": "Russia"},
                False,
            ),
            ImageSignalItem(
                "hostile_state_location",
                {"country": "RU", "country_uk": "Росія", "country_en": "Russia"},
                True,
            ),
        ],
        search_links=[("TinEye", "https://tineye.com/search?url=x")],
        search_withheld=None,
        status="relevant",
        decided_by="analyst-one",
        decided_at=WHEN,
        decision_note="Знято в Бєлгороді.",
        added_by="analyst-one",
        added_at=WHEN,
        evidence="E7",
        thumbnail_evidence=None,
        preview=PREVIEW,
        thumbnail=None,
    )
    return replace(item, **changes)  # type: ignore[arg-type]


def test_an_image_is_reported_with_its_signs_links_and_preview() -> None:
    html = render_html(replace(report(), images=[image_item()]), "en")
    assert "<h2>Images</h2>" in html
    assert "Taken in a hostile state: Russia" in html
    assert "Place taken, by GPS: Russia" in html
    assert "from the mention \u201cSupplier with a Russian co-founder\u201d" in html
    assert 'href="https://tineye.com/search?url=x"' in html
    assert "131 KB" in html
    assert "yandex." not in html.lower()  # named in the limitations, never linked
    assert f"data:image/png;base64,{PREVIEW}" in html
    ukrainian = render_html(replace(report(), images=[image_item()]), "uk")
    assert "Знято в державі-агресорі: Росія" in ukrainian
    assert "зі згадки «Supplier with a Russian co-founder»" in ukrainian
    assert "131 КБ" in ukrainian


def test_a_report_with_images_renders_to_pdf() -> None:
    thumbnail = base64.b64encode(inspect_image(jpeg(scene(mark=3))).preview_png).decode()
    item = image_item(thumbnail=thumbnail, thumbnail_evidence="E8")
    pdf = render_pdf(render_html(replace(report(), images=[item]), "en"))
    assert pdf.startswith(b"%PDF-")


@pytest.mark.parametrize(
    ("withheld", "english"),
    [
        ("person", "searching by a face is face recognition"),
        ("not_public", "not offered for images that are not public"),
    ],
)
def test_the_report_says_why_there_is_no_reverse_search(withheld: str, english: str) -> None:
    item = image_item(search_links=[], search_withheld=withheld)
    assert english in render_html(replace(report(), images=[item]), "en")


@pytest.mark.parametrize(
    ("signal", "english"),
    [
        (ImageSignalItem("location", {"country": ""}, False), "outside every country outline"),
        (
            ImageSignalItem(
                "location", {"country": "UA", "country_en": "Ukraine", "on_coast": "True"}, False
            ),
            "Ukraine (by the coast, from the nearest land)",
        ),
        (ImageSignalItem("gps_unusable", {"note": "zero"}, False), "zeros, as a phone writes"),
        (
            ImageSignalItem(
                "location",
                {"country": "UA", "country_en": "Ukraine", "nearby": "RU", "nearby_en": "Russia"},
                False,
            ),
            "Place taken, by GPS: Ukraine; within a few kilometres also: Russia",
        ),
        (
            ImageSignalItem(
                "location",
                {"country": "", "nearby": "PL,UA", "nearby_en": "Poland, Ukraine"},
                False,
            ),
            "outside every country outline; within a few kilometres: Poland, Ukraine",
        ),
        (
            ImageSignalItem("near_duplicate", {"label": "a.jpg", "distance": "3"}, False),
            "Nearly the same as another image in the case: a.jpg (3 of 64 bits differ)",
        ),
        (ImageSignalItem("no_camera_metadata", {"format": "PNG"}, False), "No camera metadata"),
    ],
)
def test_each_kind_of_sign_has_wording(signal: ImageSignalItem, english: str) -> None:
    html = render_html(replace(report(), images=[image_item(signals=[signal])]), "en")
    assert english in html


def test_a_report_without_images_has_no_images_section() -> None:
    assert "<h2>Images</h2>" not in render_html(report(), "en")


def warning(code: str, **values: object) -> dict[str, object]:
    return {"code": code, "values": values}


def test_an_edited_submitted_document_is_drafted_with_every_sign() -> None:
    draft = drafting.image_finding(
        {"file_name": "letter.jpg", "provenance": "submitted", "depicts": "document"},
        [
            warning("editing_software", software="Adobe Photoshop 25.0"),
            warning("modified_after_taken", taken="2024-11-02 15:40:11", modified="2026-11-27"),
            warning("thumbnail_differs", changed_percent=3.9),
            warning("reference_match", label="Template", distance=2),
            warning("no_camera_metadata", format="JPEG"),
        ],
    )
    assert draft.title_en == "Signs that a submitted image was altered"
    assert draft.statement_en.startswith('The image "letter.jpg" (a document), submitted by')
    for part in ("Adobe Photoshop 25.0", "after it was taken on", "3.9% of blocks", "Template"):
        assert part in draft.statement_en
    assert "Метадані легко змінити" in draft.statement_uk
    assert "camera metadata" not in draft.statement_en  # descriptions are not findings


def test_a_relevant_image_without_warnings_is_drafted_without_the_caveat() -> None:
    draft = drafting.image_finding(
        {"file_name": "a.png", "provenance": "submitted", "depicts": "other"}, []
    )
    assert draft.title_en == "Submitted image relevant to the vetting"
    assert "Metadata is easy" not in draft.statement_en
    found = drafting.image_finding(
        {"file_name": "a.png", "provenance": "found_online", "depicts": "object"}, []
    )
    assert found.title_en == "Image from public sources"


def test_the_candidate_s_own_photo_is_placed_by_country_only() -> None:
    draft = drafting.image_finding(
        {"file_name": "d.jpg", "provenance": "submitted", "depicts": "document"},
        [
            warning("location", lat=50.5958, lon=36.5873, country="RU"),
            warning("hostile_state_location", country="RU"),
        ],
    )
    assert "taken in the Russian Federation." in draft.statement_en
    assert "50.5958" not in draft.statement_en + draft.statement_uk


def test_a_photo_taken_in_or_near_a_hostile_state_is_drafted_so() -> None:
    location = warning("location", lat=50.5958, lon=36.5873, country="RU")
    taken = drafting.image_finding(
        {"file_name": "w.jpg", "provenance": "found_online", "depicts": "place"},
        [location, warning("hostile_state_location", country="RU")],
    )
    assert taken.title_en == "Image taken in a hostile state"
    assert "taken in the Russian Federation (50.5958, 36.5873)" in taken.statement_en
    assert "зроблено в Російській Федерації" in taken.statement_uk
    elsewhere = drafting.image_finding(
        {"file_name": "w.jpg", "provenance": "found_online", "depicts": "place"},
        [warning("hostile_state_location", country="XX", country_uk="Ікс", country_en="Ex")],
    )
    assert "taken in Ex." in elsewhere.statement_en
    near = drafting.image_finding(
        {"file_name": "w.jpg", "provenance": "other", "depicts": "place"},
        [warning("near_hostile_state", nearby="RU", nearby_uk="Росія", nearby_en="Russia")],
    )
    assert near.title_en == "Image taken near the border of a hostile state"
    assert "border with Russia" in near.statement_en


runner = CliRunner()


def test_image_inspect_shows_what_a_file_says(tmp_path: Path) -> None:
    path = tmp_path / "photo.jpg"
    path.write_bytes(jpeg(software="Adobe Photoshop 25.0", gps=(50.5958, 36.5873)))
    shown = runner.invoke(app, ["image", "inspect", str(path)])
    assert shown.exit_code == 0, shown.output
    assert "photo.jpg: JPEG 320x240" in shown.output
    assert "gps: 50.595800, 36.587300 (Russia)" in shown.output
    assert "signal hostile_state_location: country=RU" in shown.output
    assert "signal editing_software: software=Adobe Photoshop 25.0" in shown.output
    as_json = runner.invoke(app, ["image", "inspect", str(path), "--json"])
    found = json.loads(as_json.output)
    assert found["facts"]["place"]["names"] == ["Росія", "Russia"]
    assert {s["code"] for s in found["signals"]} >= {"location", "hostile_state_location"}


def test_image_inspect_refuses_what_is_not_a_readable_image(tmp_path: Path) -> None:
    missing = runner.invoke(app, ["image", "inspect", str(tmp_path / "none.jpg")])
    assert missing.exit_code == 1
    assert "is not a file" in str(missing.exception)
    big = tmp_path / "big.jpg"
    big.write_bytes(b"\xff\xd8\xff" + b"\x00" * (20 * 1024 * 1024))
    refused = runner.invoke(app, ["image", "inspect", str(big)])
    assert "larger than" in str(refused.exception)


DB = "postgresql+psycopg://u:p@localhost:1/db"  # never connected to in these tests


def test_with_a_capture_service_images_are_decoded_there() -> None:
    remote = Settings.model_validate(
        {
            "database_url": DB,
            "capture_service_url": "http://capture:8100",
            "capture_token": SecretStr("t" * 32),
        }
    )
    with wired(remote) as wiring:
        assert isinstance(wiring.images.inspector, RemoteImaging)
        assert wiring.images.downloader is wiring.images.inspector
    with wired(Settings.model_validate({"database_url": DB})) as wiring:
        assert isinstance(wiring.images.inspector, LocalInspector)
        assert isinstance(wiring.images.downloader, ImageDownloader)
        assert wiring.images.countries.name("UA") == ("Україна", "Ukraine")
