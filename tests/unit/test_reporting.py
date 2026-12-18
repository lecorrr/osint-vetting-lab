from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from vetlab.blobs import BlobStore, EvidenceIntegrityError
from vetlab.core.risk import Label
from vetlab.errors import ConfigError, InvalidInputError
from vetlab.reporting import i18n
from vetlab.reporting.model import (
    CheckItem,
    ClaimItem,
    EvidenceItem,
    FindingItem,
    LevelInfo,
    MatchItem,
    Reason,
    ReportData,
    SourceStatus,
)
from vetlab.reporting.render import _css_string, render_html, render_pdf
from vetlab.settings import Settings, load_policy

LEVEL = LevelInfo("high", Label("Високий", "High"), Label("Передати.", "Refer."))


def report(note: str = "Checked.") -> ReportData:
    return ReportData(
        reference="VET-2026-TEST01",
        generated_at=datetime(2026, 12, 17, 10, 0, tzinfo=UTC),
        approved=False,
        position="Analyst",
        purpose="Vetting",
        legal_basis="Consent",
        analyst="analyst-one",
        approver=None,
        approved_at=None,
        retention_until=date(2027, 12, 17),
        subject_name="Тест Тест Тестович",
        subject_latin="Test Test",
        birth_date=date(1990, 1, 2),
        citizenships=["UA"],
        declared_no_interests=True,
        consent_given_on=date(2026, 12, 1),
        consent_scopes=[Label("Санкції", "Sanctions")],
        consent_document="E2",
        screened_at=datetime(2026, 12, 17, 9, 0, tzinfo=UTC),
        sources=[
            SourceStatus(Label("Джерело", "Source"), "skipped", "outside_consent", "B", None, None)
        ],
        overall=LEVEL,
        levels=[LEVEL],
        matrix=[[(0, "low")] * 5 for _ in range(5)],
        findings=[
            FindingItem(
                1,
                Label("Кат", "Cat"),
                Label("Назва", "Title"),
                Label("Текст", "Statement"),
                "B",
                2,
                4,
                4,
                "high",
                Label("Високий", "High"),
                ["E1"],
            )
        ],
        claims=[
            ClaimItem(
                "Org",
                "GB",
                "ZZ000001",
                "director",
                None,
                date(2019, 1, 1),
                None,
                [
                    CheckItem(
                        "discrepancy",
                        "started_before_registration",
                        "high",
                        {"claimed_start": "2019-01-01"},
                        "E1",
                    )
                ],
            )
        ],
        other_checks=[],
        matches=[
            MatchItem(
                Label("Джерело", "Source"),
                "person",
                "weak",
                "0.65",
                "Name",
                [("role", "founder"), ("register_status", "зареєстровано")],
                [Reason("birth_date_conflict", {"record": "1968"})],
                [("founder", "ТОВ «X» (UA-EDR:1)"), ("co_owner", "АТ «Y»")],
                "rejected",
                "analyst-one",
                datetime(2026, 12, 17, tzinfo=UTC),
                note,
                "E1",
            )
        ],
        evidence=[
            EvidenceItem(
                "E1",
                "Company record",
                "register_record",
                "ua_edr",
                "ua_edr:1",
                datetime(2026, 12, 17, tzinfo=UTC),
                "a" * 64,
            )
        ],
    )


def test_the_english_report_translates_codes_and_marks_a_draft() -> None:
    html = render_html(report(), "en")
    assert "DRAFT: not approved by a supervisor" in html
    assert "date of birth differs (1968)" in html
    assert "the stated start 2019-01-01 is before registration on ?" in html  # missing value
    assert "<td>registered</td>" in html
    assert "founder: ТОВ «X» (UA-EDR:1) → co-owner: АТ «Y»" in html
    assert "17 December 2027" in html


def test_the_ukrainian_report_uses_ukrainian_labels() -> None:
    html = render_html(report(), "uk")
    assert "ЧЕРНЕТКА" in html
    assert "засновник: ТОВ «X» (UA-EDR:1)" in html
    assert "17.12.2027" in html


def test_people_and_sources_cannot_inject_markup() -> None:
    html = render_html(report(note='<script>alert("x")</script>'), "en")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_css_strings_cannot_close_the_style_element() -> None:
    escaped = str(_css_string('VET"</style><script>'))
    assert '"' not in escaped.replace('\\"', "")
    assert "<" not in escaped
    assert ">" not in escaped


def test_unknown_languages_are_refused() -> None:
    with pytest.raises(InvalidInputError, match="language"):
        render_html(report(), "de")


def test_pdfs_render_and_never_fetch_external_resources() -> None:
    pdf = render_pdf(
        '<html><body><p>Тест</p><img src="https://example.org/x.png">'
        '<img src="file:///etc/passwd"></body></html>'
    )
    assert pdf.startswith(b"%PDF-")
    assert b"passwd" not in pdf


def test_phrases_with_missing_or_odd_values_still_render() -> None:
    assert i18n.formatted(i18n.CHECKS, "no_such_code", {}, "en") == "no_such_code"
    assert i18n.formatted(
        i18n.CHECKS,
        "hostile_state_link",
        {"organisation": "X", "co_owner": "Y", "country": "RU"},
        "en",
    ) == ("co-owner of X: Y; registered in the Russian Federation")
    assert i18n.formatted({"k": ("{0}", "{0}")}, "k", {}, "en") == "{0}"


def test_the_blob_store_keeps_files_once_and_notices_tampering(tmp_path: Path) -> None:
    store = BlobStore(tmp_path)
    digest = store.put(b"evidence")
    assert store.put(b"evidence") == digest
    assert store.get(digest) == b"evidence"
    path = tmp_path / digest[:2] / digest[2:4] / digest
    path.write_bytes(b"changed")
    with pytest.raises(EvidenceIntegrityError, match="no longer matches"):
        store.get(digest)
    store.delete(digest)
    with pytest.raises(EvidenceIntegrityError, match="missing"):
        store.get(digest)
    with pytest.raises(ValueError, match="SHA-256"):
        store.get("../../etc/passwd")


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("database_url", "sqlite:///x.db", "postgresql\\+psycopg"),
        ("companies_house_url", "http://api.example.org", "https"),
        ("http_timeout_s", 0, "greater than 0"),
    ],
)
def test_settings_refuse_unsafe_values(field: str, value: object, message: str) -> None:
    values: dict[str, object] = {"database_url": "postgresql+psycopg://u:p@localhost/db"}
    values[field] = value
    with pytest.raises(ValidationError, match=message):
        Settings.model_validate(values)


def test_settings_accept_loopback_http_and_default_to_the_packaged_policy() -> None:
    settings = Settings.model_validate(
        {
            "database_url": "postgresql+psycopg://u:p@localhost/db",
            "courtlistener_url": "http://127.0.0.1:8090/courtlistener/",
        }
    )
    assert settings.courtlistener_url == "http://127.0.0.1:8090/courtlistener"
    assert settings.owner_url == settings.database_url
    assert settings.policy.level(5, 5).id == "critical"


def test_a_missing_or_malformed_policy_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_policy(tmp_path / "missing.yaml")
    (tmp_path / "list.yaml").write_text("- a\n- b\n")
    with pytest.raises(ConfigError, match="mapping"):
        load_policy(tmp_path / "list.yaml")
    (tmp_path / "bad.yaml").write_text("version: [unclosed\n")
    with pytest.raises(ConfigError, match="cannot read"):
        load_policy(tmp_path / "bad.yaml")
