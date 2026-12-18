import base64
import io
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from PIL import Image
from pydantic import SecretStr

from tests.unit.test_reporting import report
from vetlab.core.risk import Label
from vetlab.errors import ConfigError
from vetlab.reporting.images import PREVIEW_WIDTH_PX, preview_png
from vetlab.reporting.model import CaptureItem, HitItem, Monitoring, MonitorLine, Reason
from vetlab.reporting.render import _NoFetching, render_html, render_pdf
from vetlab.services import drafting
from vetlab.services.monitoring import build_monitoring
from vetlab.settings import Settings, load_monitoring, load_policy

DB = "postgresql+psycopg://u:p@localhost/db"


def png(width: int, height: int) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(out, format="PNG")
    return out.getvalue()


# The operator's monitoring file


def test_a_monitoring_file_lists_feeds_and_channels(tmp_path: Path) -> None:
    path = tmp_path / "monitoring.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "feeds": [{"name": "it-forum", "url": "https://forum.example/rss"}],
                "telegram_channels": ["@kyiv_hardware_jobs", "kyiv_hardware_jobs"],
            }
        )
    )
    config = load_monitoring(path)
    assert [feed.name for feed in config.feeds] == ["it-forum"]
    assert config.telegram_channels == ("kyiv_hardware_jobs",)
    assert load_monitoring(None).feeds == ()


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ({"version": 2}, "version must be 1"),
        ({"version": 1, "extra": []}, "unknown"),
        ({"version": 1, "feeds": "x"}, "must be lists"),
        ({"version": 1, "feeds": [{"name": "x"}]}, "exactly a name and a url"),
        ({"version": 1, "feeds": [{"name": "Bad Name", "url": "https://a.example"}]}, "slug"),
        ({"version": 1, "feeds": [{"name": "ok", "url": "http://a.example"}]}, "https"),
        (
            {
                "version": 1,
                "feeds": [
                    {"name": "same", "url": "https://a.example"},
                    {"name": "same", "url": "https://b.example"},
                ],
            },
            "unique",
        ),
        ({"version": 1, "telegram_channels": ["no"]}, "public channel"),
    ],
)
def test_a_broken_monitoring_file_names_its_problem(document: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        build_monitoring(document)


def test_unreadable_monitoring_files_are_config_errors(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_monitoring(tmp_path / "missing.yaml")
    (tmp_path / "list.yaml").write_text("- a\n")
    with pytest.raises(ConfigError, match="mapping"):
        load_monitoring(tmp_path / "list.yaml")


def test_a_policy_copied_from_an_older_version_fails_at_startup(tmp_path: Path) -> None:
    shipped = yaml.safe_load(
        (Path(__file__).parents[2] / "src/vetlab/policy.yaml").read_text(encoding="utf-8")
    )
    del shipped["sources"]["gdelt"]
    del shipped["categories"]["adverse_media"]
    path = tmp_path / "old.yaml"
    path.write_text(yaml.safe_dump(shipped, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ConfigError, match=r"does not define gdelt, adverse_media"):
        load_policy(path)


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"capture_service_url": "http://capture:8100"}, "VETLAB_CAPTURE_TOKEN"),
        ({"wayback_access_key": SecretStr("a")}, "both"),
    ],
)
def test_settings_that_only_work_in_pairs_are_checked(
    values: dict[str, object], message: str
) -> None:
    settings = Settings.model_validate({"database_url": DB, **values})
    with pytest.raises(ConfigError, match=message):
        settings.check()


def test_a_copy_of_the_settings_reads_its_own_files(tmp_path: Path) -> None:
    settings = Settings.model_validate({"database_url": DB})
    assert settings.monitoring.feeds == ()
    path = tmp_path / "monitoring.yaml"
    path.write_text("version: 1\ntelegram_channels: [kyiv_hardware_jobs]\n")
    copied = settings.model_copy(update={"monitoring_file": path})
    assert copied.monitoring.telegram_channels == ("kyiv_hardware_jobs",)
    assert settings.monitoring.telegram_channels == ()


def test_the_capture_service_address_must_be_a_web_address() -> None:
    with pytest.raises(ValueError, match="http"):
        Settings.model_validate({"database_url": DB, "capture_service_url": "capture:8100"})
    settings = Settings.model_validate(
        {"database_url": DB, "capture_service_url": "http://capture:8100/"}
    )
    assert settings.capture_service_url == "http://capture:8100"


# The report's monitoring and saved-page sections


def hit(status: str, note: str | None) -> HitItem:
    return HitItem(
        Label("Публічні канали Telegram", "Public Telegram channels"),
        "@chan: <b>post</b>",
        "https://t.me/chan/1",
        datetime(2026, 12, 13, 9, 30, tzinfo=UTC),
        "Хто працював з Тарасом Остапчуком?",
        "person",
        "strong",
        "0.90",
        [Reason("name_in_text", {}), Reason("known_org_in_text", {"record": "Борей"})],
        status,
        "analyst-one" if note else None,
        datetime(2026, 12, 18, tzinfo=UTC) if note else None,
        note,
        "E3",
        ["E5"] if status == "relevant" else [],
    )


def monitored() -> Any:
    preview = base64.b64encode(preview_png(png(1280, 900))).decode()
    return report().__class__(
        **{
            **report().__dict__,
            "emails": ["t.ostapchuk@mail.example"],
            "profiles": ["https://profiles.example/in/x"],
            "monitoring": Monitoring(
                24,
                date(2027, 1, 17),
                False,
                "case_approved",
                1,
                datetime(2026, 9, 19, tzinfo=UTC),
                datetime(2026, 12, 18, tzinfo=UTC),
                [
                    MonitorLine(Label("GDELT", "GDELT"), "C", 1, 1, 0, None, 2, 2),
                    MonitorLine(Label("Стрічки", "Feeds"), "C", 1, 0, 0, "not_configured", 0, 0),
                ],
                [hit("relevant", "Повне ім'я з назвою компанії.")],
                [hit("irrelevant", "Лише ініціал.")],
                [hit("pending", None)],
            ),
            "captures": [
                CaptureItem(
                    "Supplier <script>",
                    "http://kyiv-ledger.example/news/x",
                    "https://kyiv-ledger.example/news/x",
                    datetime(2026, 12, 18, tzinfo=UTC),
                    200,
                    False,
                    True,
                    2,
                    "E5",
                    "E6",
                    preview,
                    "saved",
                    "https://web.archive.org/web/20261218/x",
                    datetime(2026, 12, 18, tzinfo=UTC),
                    None,
                    "analyst-one",
                )
            ],
        }
    )


def test_the_english_report_shows_monitoring_and_saved_pages() -> None:
    html = render_html(monitored(), "en")
    for text in (
        "Media monitoring",
        "every 24 h, until 17 January 2027",
        "stopped (the case was approved)",
        "succeeded: 1 of 1",
        "not configured on this server",
        "Mentions relevant to the vetting",
        "Mentions set aside",
        "Mentions awaiting a decision",
        "the text also names the person&#39;s company (Борей)",
        "saved page: E5",
        "Saved web pages",
        "Final address",
        "the page did not finish loading",
        "the screenshot is cut off at the bottom",
        "requests to non-public addresses refused: 2",
        "saved by the archive on 18 December 2026",
        "Email addresses (declared)",
        'src="data:image/png;base64,',
    ):
        assert text in html, text
    assert "<script>" not in html
    assert "&lt;b&gt;post&lt;/b&gt;" in html


def test_the_ukrainian_report_says_the_same_in_ukrainian() -> None:
    html = render_html(monitored(), "uk")
    for text in (
        "Моніторинг медіа",
        "кожні 24 год, до 17.01.2027",
        "зупинено (справу затверджено)",
        "успішно: 1 з 1",
        "Згадки, що стосуються справи",
        "Збережені вебсторінки",
        "збережено архівом 18.12.2026",
    ):
        assert text in html, text


def test_the_pdf_embeds_the_preview_and_nothing_else() -> None:
    pdf = render_pdf(render_html(monitored(), "en"))
    assert pdf.startswith(b"%PDF-")
    assert b"/Subtype /Image" in pdf


def test_only_embedded_png_images_are_let_through() -> None:
    fetcher = _NoFetching()
    image = png(4, 4)
    response = fetcher.fetch("data:image/png;base64," + base64.b64encode(image).decode())
    assert response.read() == image  # type: ignore[attr-defined]
    for url in (
        "data:image/png;base64,not base64!",
        "data:image/png;base64," + base64.b64encode(b"GIF89a").decode(),
        "data:text/html;base64,PHNjcmlwdD4=",
        "file:///etc/passwd",
        "https://example.org/x.png",
    ):
        with pytest.raises(ValueError, match=r"external resources|not valid base64"):
            fetcher.fetch(url)


def test_previews_are_the_top_of_the_page_at_report_width() -> None:
    tall = Image.open(io.BytesIO(preview_png(png(1280, 9000))))
    assert tall.width == PREVIEW_WIDTH_PX
    assert tall.height < 1200
    small = Image.open(io.BytesIO(preview_png(png(400, 300))))
    assert small.size == (400, 300)


# Drafts


def test_a_breach_draft_lists_the_breaches_and_advises_on_passwords() -> None:
    draft = drafting.breach_exposure(
        {
            "email": "v@mail.example",
            "breaches": [
                {
                    "title": "PasteBay",
                    "breach_date": "2023-08-19",
                    "data_classes": ["Email addresses", "Passwords"],
                    "fabricated": True,
                }
            ],
        }
    )
    assert (
        "PasteBay, 2023-08-19: адреси електронної пошти, паролі (позначено як сфабрикований)"
        in (draft.statement_uk)
    )
    assert "two-factor authentication" in draft.statement_en
    quiet = drafting.breach_exposure(
        {"email": "v@mail.example", "breaches": [{"title": "Shop", "data_classes": ["Names"]}]}
    )
    assert "passwords" not in quiet.statement_en


def test_media_drafts_name_where_and_when_the_mention_appeared() -> None:
    person = drafting.media_mention(
        {"title": "T", "snippet": "S", "published": "2026-12-13", "target": "person"},
        ("Публічні канали Telegram", "Public Telegram channels"),
    )
    assert person.title_en == "Media mention of the person"
    assert '"T" (Public Telegram channels, 2026-12-13). Excerpt: "S".' in person.statement_en
    company = drafting.media_mention(
        {
            "title": "T",
            "snippet": "S",
            "published": None,
            "target": "organisation",
            "matched": "Борей",
        },
        ("Стрічки", "Feeds"),
    )
    assert company.title_uk == "Згадка пов'язаної компанії в медіа"
    assert "Борей" in company.statement_uk
    assert "(Стрічки)" in company.statement_uk
