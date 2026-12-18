import io
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from vetlab.errors import DataFormatError, InvalidInputError, SourceError
from vetlab.sources import edr, opensanctions
from vetlab.sources.companies_house import CompaniesHouse, claim_role
from vetlab.sources.courtlistener import CourtListener
from vetlab.sources.http import MAX_BODY_BYTES, HttpSource
from vetlab.synthetic import files
from vetlab.synthetic.server import RunningServer, serve_in_background
from vetlab.synthetic.world import BOREI, DATA_VECTOR, NORTHGATE, build_world

WORLD = build_world()


# ЄДР (UO.zip)


@pytest.fixture(scope="module")
def subjects(tmp_path_factory: pytest.TempPathFactory) -> list[edr.Subject]:
    archive = tmp_path_factory.mktemp("edr") / "UO.zip"
    archive.write_bytes(files.edr_zip(WORLD))
    stats = edr.ParseStats()
    with edr.open_uo_xml(archive) as stream:
        parsed = list(edr.read_subjects(stream, stats))
    assert stats.subjects == len(WORLD.edr)
    return parsed


def test_every_subject_is_read_from_the_windows_1251_archive(subjects: list[edr.Subject]) -> None:
    assert len(subjects) == len(WORLD.edr)
    borei = [subject for subject in subjects if subject.edrpou == BOREI]
    assert [subject.active for subject in borei] == [True, False]
    live = borei[0]
    assert live.name == "ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ «БОРЕЙ ТЕХПОСТАЧ»"
    assert live.registered_on == date(2019, 10, 8)
    assert live.capital_uah == Decimal("1000000.00")


def test_owners_and_officers_are_read_with_their_details(subjects: list[edr.Subject]) -> None:
    live = next(s for s in subjects if s.edrpou == BOREI and s.active)
    founders = [role for role in live.roles if role.kind is edr.RoleKind.FOUNDER]
    assert founders[0].name == "ОСТАПЧУК ТАРАС МИКОЛАЙОВИЧ"
    assert (founders[0].citizenship, founders[0].share_uah) == ("Україна", Decimal("350000.00"))
    assert founders[1].name.startswith("АКЦІОНЕРНЕ ТОВАРИСТВО «СЄВЄРНИЙ КОНТУР»")
    beneficiary = next(role for role in live.roles if role.kind is edr.RoleKind.BENEFICIARY)
    assert (beneficiary.share_percent, beneficiary.position) == (
        Decimal(35),
        "Прямий вирішальний вплив",
    )
    signer = next(role for role in live.roles if role.kind is edr.RoleKind.SIGNER)
    assert (signer.name, signer.position) == ("ГРИЩЕНКО ЮРІЙ ВАСИЛЬОВИЧ", "керівник")


def test_a_filed_reason_for_no_beneficial_owner_is_kept_apart(subjects: list[edr.Subject]) -> None:
    vector = next(s for s in subjects if s.edrpou == DATA_VECTOR)
    assert vector.beneficiary_absence is not None
    assert vector.beneficiary_absence.startswith("Кінцевий бенефіціарний власник відсутній")
    assert edr.RoleKind.BENEFICIARY not in {role.kind for role in vector.roles}


@pytest.mark.parametrize(
    ("raw", "name", "code", "share"),
    [
        (
            "ДЕРЖАВНА УСТАНОВА «ФОНД»; 01234567; розмір частки - 0,00 грн.",
            "ДЕРЖАВНА УСТАНОВА «ФОНД»",
            "01234567",
            Decimal(0),
        ),
        ("ФІЗИЧНІ ОСОБИ", "ФІЗИЧНІ ОСОБИ", None, None),
        (
            "ДЕМО ОЛЕНА ПЕТРІВНА; громадянство: Україна; розмір частки - 1 234 567,89 грн.",
            "ДЕМО ОЛЕНА ПЕТРІВНА",
            None,
            Decimal("1234567.89"),
        ),
    ],
)
def test_founder_text_is_read(raw: str, name: str, code: str | None, share: Decimal | None) -> None:
    role = edr.parse_founder(raw)
    assert (role.name, role.code, role.share_uah) == (name, code, share)


def test_direct_and_indirect_beneficial_shares_are_told_apart() -> None:
    both = edr.parse_beneficiary(
        "Демо Іван Іванович; громадянство: Україна; Непрямий вирішальний "
        "вплив; відсоток частки (непрямий вплив) - 12.5"
    )
    assert both.share_percent == Decimal("12.5")
    direct = edr.parse_beneficiary(
        "Демо Іван Іванович; громадянство: Україна; Прямий та непрямий "
        "вирішальний вплив; відсоток частки - 40; відсоток частки "
        "(непрямий вплив) - 10"
    )
    assert direct.share_percent == Decimal(40)


@pytest.mark.parametrize(
    ("raw", "name", "position"),
    [
        ("ДЕМО ПЕТРО ІВАНОВИЧ - керівник", "ДЕМО ПЕТРО ІВАНОВИЧ", "керівник"),
        (
            "ДЕМО ПЕТРО ІВАНОВИЧ; може вчиняти дії від імені - представник",
            "ДЕМО ПЕТРО ІВАНОВИЧ",
            "представник",
        ),
        ("ДЕМО ПЕТРО ІВАНОВИЧ; підписант", "ДЕМО ПЕТРО ІВАНОВИЧ", "підписант"),
    ],
)
def test_signer_text_is_read(raw: str, name: str, position: str) -> None:
    role = edr.parse_signer(raw)
    assert (role.name, role.position) == (name, position)


def test_member_text_and_odd_numbers_and_dates() -> None:
    member = edr.parse_member("ДЕМО ОЛЕГ ОЛЕГОВИЧ; Голова Наглядової ради")
    assert (member.name, member.position) == ("ДЕМО ОЛЕГ ОЛЕГОВИЧ", "Голова Наглядової ради")
    assert edr.parse_amount("не вказано") is None
    assert edr.parse_amount("") is None
    assert edr.parse_amount("Infinity") is None
    assert edr.parse_first_date("Дата запису: 31.02.2020; 01.03.2020") is None
    assert edr.parse_first_date("Дата: 12.07.2007, номер 1") == date(2007, 7, 12)


def zip_of(tmp_path: Path, members: dict[str, bytes]) -> Path:
    path = tmp_path / f"UO-{len(list(tmp_path.iterdir()))}.zip"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, data in members.items():
            bundle.writestr(name, data)
    return path


def test_unsafe_or_unexpected_archives_are_refused(tmp_path: Path) -> None:
    (tmp_path / "plain.txt").write_text("not a zip")
    cases = [
        (tmp_path / "plain.txt", "not a zip"),
        (zip_of(tmp_path, {"FOP.xml": b"<a/>", "FSU.xml": b"<a/>"}), "one legal-entity XML"),
        (
            zip_of(tmp_path, {"UO.xml": b"<DATA>" + b" " * 3_000_000 + b"</DATA>"}),
            "implausibly large",
        ),
    ]
    for archive, message in cases:
        with pytest.raises(DataFormatError, match=message), edr.open_uo_xml(archive):
            pass


def test_xml_with_entities_or_broken_syntax_is_refused(tmp_path: Path) -> None:
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa">]>'
        b"<DATA><SUBJECT><NAME>&a;</NAME></SUBJECT></DATA>"
    )
    with pytest.raises(DataFormatError, match="refused"):
        list(edr.read_subjects(io.BytesIO(bomb)))
    with pytest.raises(DataFormatError, match="malformed"):
        list(edr.read_subjects(io.BytesIO(b"<DATA><SUBJECT></DATA>")))


def test_records_without_a_code_or_name_are_counted_and_skipped() -> None:
    xml = (
        "<DATA><SUBJECT><NAME>ТОВ «Х»</NAME></SUBJECT>"
        "<SUBJECT><EDRPOU>12345678</EDRPOU></SUBJECT></DATA>"
    ).encode()
    stats = edr.ParseStats()
    assert list(edr.read_subjects(io.BytesIO(xml), stats)) == []
    assert (stats.subjects, stats.without_code) == (2, 2)


# OpenSanctions (targets.simple.csv)


def read_csv(data: bytes) -> tuple[list[opensanctions.SanctionsEntity], opensanctions.ParseStats]:
    stats = opensanctions.ParseStats()
    entities = list(
        opensanctions.read_entities(io.StringIO(data.decode("utf-8"), newline=""), stats)
    )
    return entities, stats


def test_entities_are_read_with_nested_values_and_kinds() -> None:
    entities, stats = read_csv(files.opensanctions_csv(WORLD))
    assert stats.skipped_schema == 1  # the vessel
    assert stats.kept == len(WORLD.sanctions) - 1
    severny = next(entity for entity in entities if entity.entity_id == "syn-sk-0001")
    assert severny.kind is opensanctions.EntityKind.SANCTIONED
    assert "АО «Северный контур»" in severny.aliases
    assert severny.countries == ("RU",)
    assert len(severny.sanctions) == 2
    assert not severny.is_person
    kinds = {entity.kind for entity in entities}
    assert opensanctions.EntityKind.PEP in kinds


def test_a_value_containing_the_separator_survives() -> None:
    header = ",".join(files.OPENSANCTIONS_COLUMNS)
    row = 'x1,Person,A B,"""Smith; John"";J. Smith",,,,,,,,,ds_peps,,,'
    entities, _ = read_csv(f"{header}\n{row}\n".encode())
    assert entities[0].aliases == ("Smith; John", "J. Smith")
    assert entities[0].kind is opensanctions.EntityKind.PEP


def test_a_csv_without_the_expected_columns_or_ids_is_refused() -> None:
    with pytest.raises(DataFormatError, match="lacks the columns"):
        read_csv(b"id,name\nx,y\n")
    header = ",".join(files.OPENSANCTIONS_COLUMNS)
    with pytest.raises(DataFormatError, match="row 1 has no id"):
        read_csv(f"{header}\n,Person,Nobody,,,,,,,,,,,,,\n".encode())


# HTTP


def http_source(
    handler: httpx.MockTransport, sleeps: list[float], max_attempts: int = 4
) -> HttpSource:
    # A mock transport opens no sockets, so the client needs no closing.
    client = httpx.Client(transport=handler, base_url="https://source.test/api")
    return HttpSource(
        client,
        source="test",
        min_interval_s=0.5,
        sleep=sleeps.append,
        monotonic=lambda: 100.0,
        now=lambda: datetime(2026, 12, 17, tzinfo=UTC),
        max_attempts=max_attempts,
    )


def test_rate_limits_are_waited_out_and_the_url_is_recorded() -> None:
    answers = iter(
        [
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(503),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    sleeps: list[float] = []
    source = http_source(httpx.MockTransport(lambda request: next(answers)), sleeps)
    fetched = source.get("/search", {"q": "Ліщинська"})
    assert fetched.json("test") == {"ok": True}
    assert (
        fetched.url
        == "https://source.test/api/search?q=%D0%9B%D1%96%D1%89%D0%B8%D0%BD%D1%81%D1%8C%D0%BA%D0%B0"
    )
    assert sleeps == [7.0, 0.5, 2.0, 0.5]  # Retry-After, pace, backoff, pace


@pytest.mark.parametrize(
    ("status", "message"),
    [(401, "rejected the credentials"), (500, "answered HTTP 500"), (429, "after 2 attempts")],
)
def test_failures_raise_with_the_reason(status: int, message: str) -> None:
    source = http_source(
        httpx.MockTransport(lambda request: httpx.Response(status)), [], max_attempts=2
    )
    with pytest.raises(SourceError, match=message):
        source.get("/x")


def test_not_found_is_an_answer_not_a_failure() -> None:
    source = http_source(httpx.MockTransport(lambda request: httpx.Response(404, json={})), [])
    assert source.get("/company/ZZ000000").status == 404


def test_timeouts_oversized_answers_and_non_json_fail_cleanly() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(SourceError, match="timed out"):
        http_source(httpx.MockTransport(timeout), []).get("/x")

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(SourceError, match="could not reach"):
        http_source(httpx.MockTransport(refused), []).get("/x")
    huge = http_source(
        httpx.MockTransport(
            lambda request: httpx.Response(200, content=b"x" * (MAX_BODY_BYTES + 1))
        ),
        [],
    )
    with pytest.raises(SourceError, match="more than"):
        huge.get("/x")
    html = http_source(httpx.MockTransport(lambda request: httpx.Response(200, text="<html>")), [])
    with pytest.raises(SourceError, match="did not return JSON"):
        html.get("/x").json("test")


def test_an_http_source_needs_at_least_one_attempt() -> None:
    with httpx.Client() as client, pytest.raises(ValueError, match="at least 1"):
        HttpSource(client, source="x", min_interval_s=0, max_attempts=0)


# Companies House and CourtListener, against the synthetic server over real HTTP


@pytest.fixture(scope="module")
def server() -> Iterator[RunningServer]:
    with serve_in_background() as running:
        yield running


@contextmanager
def companies_house_client(
    server: RunningServer, key: str = "synthetic-key"
) -> Iterator[CompaniesHouse]:
    with httpx.Client(base_url=server.companies_house, auth=httpx.BasicAuth(key, "")) as client:
        yield CompaniesHouse(HttpSource(client, source="gb_companies_house", min_interval_s=0))


@pytest.fixture
def house(server: RunningServer) -> Iterator[CompaniesHouse]:
    with companies_house_client(server) as client:
        yield client


def test_officer_search_and_appointments(server: RunningServer, house: CompaniesHouse) -> None:
    hits, fetched = house.search_officers("Jonathan Hale")
    assert fetched.url.startswith(server.companies_house + "/search/officers?q=Jonathan+Hale")
    hale = next(hit for hit in hits if hit.name == "Jonathan Peter HALE")
    assert hale.birth == "1979-11"
    assert hale.appointments_path is not None
    appointments, _ = house.appointments(hale.appointments_path)
    assert [(a.company_number, a.role) for a in appointments] == [(NORTHGATE, "director")]


def test_company_profile_and_officers(house: CompaniesHouse) -> None:
    profile, _ = house.company(NORTHGATE.lower())
    assert profile is not None
    assert profile.created_on == date(2021, 6, 2)
    officers, _ = house.officers(NORTHGATE)
    assert {(o.name, claim_role(o.role)) for o in officers} == {
        ("HALE, Jonathan Peter", claim_role("director")),
        ("AMIN, Rahul", None),
    }
    missing, fetched = house.company("ZZ000001")
    assert missing is None
    assert fetched.status == 404
    assert house.officers("ZZ000001")[0] == []


def test_companies_house_refuses_a_missing_key_and_bad_input(
    server: RunningServer, house: CompaniesHouse
) -> None:
    with (
        companies_house_client(server, key="") as keyless,
        pytest.raises(SourceError, match="rejected the credentials"),
    ):
        keyless.search_officers("Hale")
    with pytest.raises(SourceError, match="unexpected appointments link"):
        house.appointments("/company/ZZ482913/officers")
    with pytest.raises(InvalidInputError, match="not a Companies House company number"):
        house.company("../../admin")


def test_case_name_search(server: RunningServer) -> None:
    with httpx.Client(
        base_url=server.courtlistener, headers={"Authorization": "Token synthetic-token"}
    ) as client:
        courts = CourtListener(
            HttpSource(client, source="us_courtlistener", min_interval_s=0),
            base_url=server.courtlistener,
        )
        hits, fetched = courts.search_case_names("Savchyn")
        with pytest.raises(SourceError, match="empty surname"):
            courts.search_case_names(' " ')
    assert {hit.case_name for hit in hits} == {
        "Brightline Ledger Inc. v. Savchyn",
        "Savchyn v. Ortega",
    }
    assert "caseName" in fetched.url
    brightline = next(hit for hit in hits if hit.case_name.startswith("Brightline"))
    assert brightline.date_filed == date(2018, 3, 9)
    assert brightline.url is not None
    assert brightline.url.startswith(server.courtlistener + "/opinion/9100412/")


def test_courtlistener_refuses_a_missing_token(server: RunningServer) -> None:
    with httpx.Client(base_url=server.courtlistener) as client:
        courts = CourtListener(HttpSource(client, source="us_courtlistener", min_interval_s=0))
        with pytest.raises(SourceError, match="rejected the credentials"):
            courts.search_case_names("Savchyn")
