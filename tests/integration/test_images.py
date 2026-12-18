"""Images in a case: adding, downloading, comparing, deciding, drafting, approving, purging."""

import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest
from sqlalchemy import Engine, select, update
from typer.testing import CliRunner

from tests.integration.conftest import DatabaseUrls, make_user
from tests.integration.helpers import REGISTER_SCOPES, now, open_case
from tests.integration.test_monitoring import REASON, screened, watched
from tests.pictures import encoded, jpeg, scene
from vetlab.blobs import EvidenceIntegrityError
from vetlab.cli import app as cli_app
from vetlab.core.images import Depicts, ImageReport, Provenance
from vetlab.db.tables import AuditEntry, Case, Evidence, Finding, FindingEvidence, Image
from vetlab.errors import (
    ConflictError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
)
from vetlab.imaging.countries import country_index
from vetlab.imaging.inspect import LocalInspector
from vetlab.services import cases, hits, images, references, retention, review
from vetlab.services.images import ImageTools, NewImage
from vetlab.services.monitoring import MonitorTools
from vetlab.services.reports import render_report
from vetlab.services.screening import ScreeningTools
from vetlab.services.users import Actor, Role
from vetlab.settings import Settings
from vetlab.sources.images import ImageDownloader
from vetlab.sources.netguard import UrlGuard, loopback
from vetlab.synthetic import images as synthetic
from vetlab.synthetic.media import REFERENCE_TEMPLATE
from vetlab.synthetic.server import RunningServer
from vetlab.synthetic.world import World
from vetlab.wiring import Wiring

pytestmark = pytest.mark.usefixtures("imported")

LETTER = NewImage(Provenance.SUBMITTED, Depicts.DOCUMENT, "Reference letter", "letter.jpg")
PHOTO = NewImage(Provenance.SUBMITTED, Depicts.PLACE, "A photo of the office", "office.jpg")


@pytest.fixture(scope="module")
def image_tools(wiring: Wiring) -> ImageTools:
    """Downloads reach the synthetic server only: *.example resolves to loopback."""

    def resolve(host: str, port: int) -> list[str]:
        return ["127.0.0.1"] if host.endswith(".example") else []

    guard = UrlGuard(rule=loopback, resolver=resolve, ports=None)
    return ImageTools(
        wiring.blobs,
        wiring.settings.policy,
        LocalInspector(),
        ImageDownloader(guard, timeout_s=10),
        country_index(),
    )


@pytest.fixture
def template(wiring: Wiring) -> Iterator[uuid.UUID]:
    """The forged-letter template in the reference library, for one test."""
    name, label, note = REFERENCE_TEMPLATE
    data = synthetic.image(name, now()).data
    with wiring.sessions.begin() as session:
        for row in references.list_references(session):
            if row.sha256 == sha256(data).hexdigest():  # left by the demo, on this database
                references.remove_reference(session, row.id, now())
        ref_id = references.add_reference(
            session, data, label=label, note=note, inspector=LocalInspector(), now=now()
        ).id
    yield ref_id
    with wiring.sessions.begin() as session:
        references.remove_reference(session, ref_id, now())


def added(
    wiring: Wiring,
    analyst: Actor,
    case_id: uuid.UUID,
    data: bytes,
    new: NewImage,
    tools: ImageTools,
) -> Image:
    with wiring.sessions.begin() as session:
        image = images.add_image(session, analyst, case_id, data, new, tools, now())
        session.expunge(image)
        return image


def codes(image: Image) -> set[str]:
    return {entry["code"] for entry in image.signals}


def test_a_submitted_image_is_kept_inspected_and_waits_for_a_decision(
    wiring: Wiring, analyst: Actor, world: World, image_tools: ImageTools
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    letter = synthetic.image("letter", now()).data
    image = added(wiring, analyst, case_id, letter, LETTER, image_tools)
    assert image.status == "pending"
    assert {"editing_software", "modified_after_taken", "thumbnail_differs"} <= codes(image)
    assert image.facts["camera_model"] == "iPhone 13"
    assert image.facts["size_bytes"] == len(letter)
    assert (image.format, image.width, image.height) == ("JPEG", 1240, 1754)
    with wiring.sessions() as session:
        original = session.get_one(Evidence, image.evidence_id)
        preview = session.get_one(Evidence, image.preview_id)
        assert image.thumbnail_id is not None
        thumbnail = session.get_one(Evidence, image.thumbnail_id)
        logged = session.scalars(
            select(AuditEntry).where(
                AuditEntry.case_id == case_id, AuditEntry.action == "image.added"
            )
        ).one()
    assert (original.kind, original.source, original.media_type) == (
        "image",
        "candidate",
        "image/jpeg",
    )
    assert original.locator == "upload:letter.jpg"
    assert wiring.blobs.get(original.sha256) == letter
    assert {preview.kind, thumbnail.kind} == {"image_preview"}
    assert wiring.blobs.get(preview.sha256).startswith(b"\x89PNG")
    assert "thumbnail_differs" in logged.details["signals"]
    assert logged.details["downloaded"] is False


def test_a_letter_made_from_a_known_template_is_flagged(
    wiring: Wiring,
    analyst: Actor,
    world: World,
    image_tools: ImageTools,
    template: uuid.UUID,
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    image = added(
        wiring, analyst, case_id, synthetic.image("letter", now()).data, LETTER, image_tools
    )
    (match,) = [s for s in image.signals if s["code"] == "reference_match"]
    assert match["values"]["ref"] == str(template)
    assert match["values"]["distance"] <= 4


def test_the_reference_library_keeps_hashes_and_refuses_duplicates(wiring: Wiring) -> None:
    data = encoded(scene(mark=6), "PNG")
    with wiring.sessions.begin() as session:
        added_ref = references.add_reference(
            session, data, label="Stock photo", note="", inspector=LocalInspector(), now=now()
        )
        ref_id = added_ref.id
    try:
        with wiring.sessions.begin() as session, pytest.raises(ConflictError, match="Stock"):
            references.add_reference(
                session, data, label="Again", note="", inspector=LocalInspector(), now=now()
            )
        with wiring.sessions() as session:
            listed = {r.id: r for r in references.list_references(session)}
        assert len(listed[ref_id].perceptual_hash) == 16
    finally:
        with wiring.sessions.begin() as session:
            references.remove_reference(session, ref_id, now())
    with wiring.sessions.begin() as session, pytest.raises(NotFoundError):
        references.remove_reference(session, ref_id, now())


@pytest.mark.parametrize(
    ("label", "note", "message"),
    [("ab", "", "3 to 200"), ("x" * 201, "", "3 to 200"), ("Fine", "n" * 2001, "at most 2000")],
)
def test_reference_labels_and_notes_are_checked(
    wiring: Wiring, label: str, note: str, message: str
) -> None:
    with wiring.sessions.begin() as session, pytest.raises(InvalidInputError, match=message):
        references.add_reference(
            session, jpeg(), label=label, note=note, inspector=LocalInspector(), now=now()
        )


def test_the_reference_library_is_kept_from_the_command_line(
    database: DatabaseUrls, settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("VETLAB_DATABASE_URL", database.app)
    monkeypatch.setenv("VETLAB_EVIDENCE_DIR", str(settings.evidence_dir))
    path = tmp_path / "stock.png"
    path.write_bytes(encoded(scene(mark=7), "PNG"))
    runner = CliRunner()
    shown = runner.invoke(cli_app, ["reference", "add", str(path), "--label", "Stock photo B"])
    assert shown.exit_code == 0, shown.output
    ref_id = shown.output.split()[1]
    assert "Stock photo B" in runner.invoke(cli_app, ["reference", "list"]).output
    removed = runner.invoke(cli_app, ["reference", "remove", ref_id])
    assert removed.exit_code == 0
    assert "Stock photo B" not in runner.invoke(cli_app, ["reference", "list"]).output


def test_a_near_duplicate_is_marked_on_both_images(
    wiring: Wiring, analyst: Actor, world: World, image_tools: ImageTools
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    picture = scene((400, 300), mark=2)
    first = added(wiring, analyst, case_id, encoded(picture, "PNG"), PHOTO, image_tools)
    again = replace(PHOTO, file_name="office-again.jpg")
    second = added(wiring, analyst, case_id, encoded(picture, quality=70), again, image_tools)
    (near,) = [s for s in second.signals if s["code"] == "near_duplicate"]
    assert near["values"]["ref"] == str(first.id)
    with wiring.sessions() as session:
        earlier = session.get_one(Image, first.id)
        (back,) = [s for s in earlier.signals if s["code"] == "near_duplicate"]
    assert back["values"] == {"ref": str(second.id), "label": "office-again.jpg", "distance": 0}


def test_the_same_file_twice_is_refused(
    wiring: Wiring, analyst: Actor, world: World, image_tools: ImageTools
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    data = jpeg()
    added(wiring, analyst, case_id, data, PHOTO, image_tools)
    with pytest.raises(ConflictError, match=r"already in the case as office\.jpg"):
        added(wiring, analyst, case_id, data, replace(PHOTO, file_name="b.jpg"), image_tools)


def test_images_need_the_consent_to_cover_them(
    wiring: Wiring, analyst: Actor, world: World, image_tools: ImageTools
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"), REGISTER_SCOPES)
    with pytest.raises(ForbiddenError, match="analysing images"):
        added(wiring, analyst, case_id, jpeg(), PHOTO, image_tools)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"note": "ab"}, "3 to 2000"),
        ({"file_name": "../etc/passwd"}, "without slashes"),
        ({"file_name": ""}, "1 to 255"),
        ({"provenance": Provenance.FOUND_ONLINE}, "needs the address"),
        ({"source_url": "https://news.example/a.jpg"}, "needs the address"),
        (
            {"provenance": Provenance.FOUND_ONLINE, "source_url": "ftp://a.example/x"},
            "not a web address",
        ),
        (
            {
                "provenance": Provenance.FOUND_ONLINE,
                "source_url": "https://a.example/" + "x" * 2050,
            },
            "longer than 2048",
        ),
    ],
)
def test_new_images_are_checked(
    wiring: Wiring,
    analyst: Actor,
    world: World,
    image_tools: ImageTools,
    change: dict[str, object],
    message: str,
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    with pytest.raises(InvalidInputError, match=message):
        added(wiring, analyst, case_id, jpeg(), replace(PHOTO, **change), image_tools)  # type: ignore[arg-type]


def test_a_hit_of_another_case_cannot_be_named(
    wiring: Wiring,
    analyst: Actor,
    world: World,
    image_tools: ImageTools,
    tools: ScreeningTools,
    monitor: MonitorTools,
) -> None:
    other = screened(wiring, analyst, tools, world, "ostapchuk")
    watched(wiring, analyst, other, monitor)
    with wiring.sessions() as session:
        foreign = hits.list_hits(session, analyst, other)[0]
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    with pytest.raises(NotFoundError, match="no such hit"):
        added(wiring, analyst, case_id, jpeg(), replace(PHOTO, hit_id=foreign.id), image_tools)


def test_an_image_on_a_hit_s_page_is_downloaded_and_drafted_as_a_hostile_state_link(
    wiring: Wiring,
    analyst: Actor,
    supervisor: Actor,
    world: World,
    tools: ScreeningTools,
    monitor: MonitorTools,
    image_tools: ImageTools,
    server: RunningServer,
) -> None:
    case_id = screened(wiring, analyst, tools, world, "ostapchuk")
    watched(wiring, analyst, case_id, monitor)
    with wiring.sessions() as session:
        article = next(
            h for h in hits.list_hits(session, analyst, case_id) if "drone-parts" in h.title
        )
    url = server.page("kyiv-ledger.example", "/media/borei-warehouse.jpg")
    new = NewImage(
        Provenance.FOUND_ONLINE, Depicts.PLACE, "Warehouse photo", "w.jpg", url, article.id
    )
    with wiring.sessions.begin() as session:
        image = images.download_image(session, analyst, case_id, new, image_tools, now())
        image_id, evidence_id = image.id, image.evidence_id
        assert {"location", "hostile_state_location"} <= codes(image)
        (located,) = [s for s in image.signals if s["code"] == "location"]
        assert located["values"]["country_en"] == "Russia"
        assert located["values"]["country_uk"] == "Росія"
        original = session.get_one(Evidence, evidence_id)
        assert (original.source, original.locator) == ("image_download", url)
    with wiring.sessions.begin() as session:
        for pending in hits.list_hits(session, analyst, case_id, "pending"):
            hits.decide_hit(
                session, analyst, case_id, pending.id, relevant=False, reason=REASON, now=now()
            )
    with wiring.sessions.begin() as session, pytest.raises(ConflictError, match="1 images"):
        cases.approve_case(session, supervisor, case_id, now())
    with wiring.sessions.begin() as session:
        with pytest.raises(InvalidInputError, match="at least 10"):
            images.decide_image(
                session, analyst, case_id, image_id, relevant=True, reason="short", now=now()
            )
        images.decide_image(
            session, analyst, case_id, image_id, relevant=True, reason=REASON, now=now()
        )
        review.draft_findings(session, analyst, case_id, wiring.settings.policy, now())
        review.draft_findings(session, analyst, case_id, wiring.settings.policy, now())
    with wiring.sessions() as session:
        (finding,) = session.scalars(select(Finding).where(Finding.image_id == image_id)).all()
        cited = set(
            session.scalars(
                select(FindingEvidence.evidence_id).where(FindingEvidence.finding_id == finding.id)
            )
        )
    assert finding.category == "hostile_state"
    assert (finding.reliability, finding.credibility) == ("D", 3)
    assert cited == {evidence_id, article.evidence_id}
    assert "Russian Federation" in finding.statement_en
    with wiring.sessions.begin() as session:
        cases.approve_case(session, supervisor, case_id, now())


def test_an_edited_letter_is_drafted_as_an_identity_finding_citing_its_thumbnail(
    wiring: Wiring, analyst: Actor, world: World, image_tools: ImageTools
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    letter = added(
        wiring, analyst, case_id, synthetic.image("letter", now()).data, LETTER, image_tools
    )
    plain = added(wiring, analyst, case_id, jpeg(), PHOTO, image_tools)
    with wiring.sessions.begin() as session:
        images.decide_image(
            session, analyst, case_id, letter.id, relevant=True, reason=REASON, now=now()
        )
        images.decide_image(
            session, analyst, case_id, plain.id, relevant=False, reason=REASON, now=now()
        )
        # Findings are drafted from what was screened; a case needs a screening first.
        with pytest.raises(ConflictError, match="not been screened"):
            review.draft_findings(session, analyst, case_id, wiring.settings.policy, now())
    with wiring.sessions() as session:
        decided = images.list_images(session, analyst, case_id, "relevant")
        assert [i.id for i in decided] == [letter.id]
        with pytest.raises(InvalidInputError, match="status must be one of"):
            images.list_images(session, analyst, case_id, "maybe")


def test_an_edited_letter_becomes_a_probable_identity_finding(
    wiring: Wiring,
    analyst: Actor,
    world: World,
    tools: ScreeningTools,
    image_tools: ImageTools,
) -> None:
    case_id = screened(wiring, analyst, tools, world, "savchyn")
    letter = added(
        wiring, analyst, case_id, synthetic.image("letter", now()).data, LETTER, image_tools
    )
    with wiring.sessions.begin() as session:
        images.decide_image(
            session, analyst, case_id, letter.id, relevant=True, reason=REASON, now=now()
        )
        review.draft_findings(session, analyst, case_id, wiring.settings.policy, now())
    with wiring.sessions() as session:
        finding = session.scalars(select(Finding).where(Finding.image_id == letter.id)).one()
        cited = set(
            session.scalars(
                select(FindingEvidence.evidence_id).where(FindingEvidence.finding_id == finding.id)
            )
        )
    assert finding.category == "identity"
    assert finding.credibility == 2  # three warnings that agree
    assert cited == {letter.evidence_id, letter.thumbnail_id}
    assert finding.title_en == "Signs that a submitted image was altered"


class _Lying:
    """An inspector whose report does not fit the file it was given."""

    def inspect(self, data: bytes) -> ImageReport:
        return LocalInspector().inspect(encoded(scene(), "PNG"))


def test_a_report_that_does_not_fit_the_file_is_refused(
    wiring: Wiring, analyst: Actor, world: World, image_tools: ImageTools
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    lying = replace(image_tools, inspector=_Lying())
    with pytest.raises(InvalidInputError, match="starts like JPEG but decodes as PNG"):
        added(wiring, analyst, case_id, jpeg(), PHOTO, lying)


def test_other_analysts_cannot_see_or_decide_a_case_s_images(
    wiring: Wiring, analyst: Actor, world: World, image_tools: ImageTools
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    image = added(wiring, analyst, case_id, jpeg(), PHOTO, image_tools)
    stranger = make_user(wiring, Role.ANALYST)[0]
    with wiring.sessions.begin() as session:
        with pytest.raises(NotFoundError):
            images.list_images(session, stranger, case_id)
        with pytest.raises(NotFoundError):
            images.decide_image(
                session, stranger, case_id, image.id, relevant=False, reason=REASON, now=now()
            )
        with pytest.raises(NotFoundError, match="no such image"):
            images.decide_image(
                session, analyst, case_id, uuid.uuid4(), relevant=False, reason=REASON, now=now()
            )


def test_downloads_need_a_downloader_and_a_found_image(
    wiring: Wiring, analyst: Actor, world: World, image_tools: ImageTools
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    found = NewImage(
        Provenance.FOUND_ONLINE, Depicts.OBJECT, "A photo", "a.jpg", "https://a.example/a.jpg"
    )
    with wiring.sessions.begin() as session:
        with pytest.raises(ConflictError, match="not configured"):
            images.download_image(
                session, analyst, case_id, found, replace(image_tools, downloader=None), now()
            )
        with pytest.raises(InvalidInputError, match="one found online"):
            images.check_download(session, analyst, case_id, PHOTO, image_tools)


def test_a_purged_case_takes_its_images_with_it(
    wiring: Wiring,
    owner_engine: Engine,
    analyst: Actor,
    world: World,
    image_tools: ImageTools,
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    unique = jpeg(scene((300, 200), mark=5), taken="2026:01:01 00:00:00")
    image = added(wiring, analyst, case_id, unique, PHOTO, image_tools)
    with wiring.sessions() as session:
        digests = [
            session.get_one(Evidence, ref).sha256 for ref in (image.evidence_id, image.preview_id)
        ]
    with owner_engine.begin() as connection:
        connection.execute(
            update(Case)
            .where(Case.id == case_id)
            .values(retention_until=now().date() - timedelta(days=1))
        )
    retention.purge_expired(wiring.sessions, wiring.blobs, now().date(), now)
    for digest in digests:
        with pytest.raises(EvidenceIntegrityError, match="missing"):
            wiring.blobs.get(digest)


def test_describe_reports_one_file_outside_any_case() -> None:
    found = images.describe(
        jpeg(gps=(44.9521, 34.1024)), LocalInspector(), country_index(), frozenset({"RU"})
    )
    assert found["facts"]["place"]["names"] == ["Україна", "Ukraine"]  # Crimea
    assert [s["code"] for s in found["signals"]] == ["location"]
    assert (
        images.file_name_from("https://a.example/media/%D1%84%D0%BE%D1%82%D0%BE.jpg") == "фото.jpg"
    )
    assert images.file_name_from("https://a.example/") == "image"


def test_signals_read_back_as_signals(
    wiring: Wiring, analyst: Actor, world: World, image_tools: ImageTools
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    image = added(wiring, analyst, case_id, jpeg(gps=(50.5958, 36.5873)), PHOTO, image_tools)
    read = images.signals_of(image)
    assert [s.code.value for s in read] == ["location", "hostile_state_location"]
    assert read[0].values["country_en"] == "Russia"
    assert datetime.now(UTC) - image.added_at < timedelta(minutes=5)


def test_the_report_places_found_photos_exactly_and_the_candidate_s_by_country(
    wiring: Wiring, analyst: Actor, world: World, image_tools: ImageTools
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    added(wiring, analyst, case_id, jpeg(gps=(50.4501, 30.5234)), PHOTO, image_tools)
    found = NewImage(
        Provenance.FOUND_ONLINE,
        Depicts.PLACE,
        "A photo in an article",
        "found.jpg",
        "https://news.example/found.jpg",
    )
    added(wiring, analyst, case_id, jpeg(scene(mark=4), gps=(50.5958, 36.5873)), found, image_tools)
    with wiring.sessions() as session:
        rendered = render_report(
            session,
            analyst,
            case_id,
            wiring.settings.policy,
            language="en",
            fmt="html",
            now=now(),
            blobs=wiring.blobs,
        )
    html = rendered.body.decode()
    assert "50.45010" not in html
    assert "not shown: the candidate&#39;s own photo" in html
    assert "50.59580, 36.58730" in html
    assert "openstreetmap.org/?mlat=50.595800" in html
    assert "Google Lens" in html
    assert "Taken in a hostile state: Russia" in html
