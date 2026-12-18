from datetime import date

import pytest
from hypothesis import given
from hypothesis import strategies as st

from vetlab.core.matching import compare_birth, match_org, match_person
from vetlab.core.model import (
    Band,
    OrgRecord,
    PersonName,
    PersonQuery,
    PersonRecord,
    ReasonCode,
)

OKSANA = PersonQuery(
    names=(PersonName("Ліщинська", "Оксана", "Ігорівна"), PersonName("Lishchynska", "Oksana")),
    birth_date=date(1991, 4, 12),
    citizenships=frozenset({"UA"}),
)


def codes(record: PersonRecord) -> set[ReasonCode]:
    return {reason.code for reason in match_person(OKSANA, record).reasons}


def test_a_name_with_a_matching_birth_date_is_a_strong_match() -> None:
    record = PersonRecord(("Oksana LISHCHYNSKA",), ("1991-04-12",), frozenset({"UA"}))
    assessment = match_person(OKSANA, record)
    assert assessment.band is Band.STRONG
    assert assessment.score == 1.0
    assert {ReasonCode.BIRTH_DATE_SAME, ReasonCode.COUNTRY_AGREES} <= codes(record)


def test_the_full_ukrainian_name_alone_is_only_a_possible_match() -> None:
    record = PersonRecord(("ЛІЩИНСЬКА ОКСАНА ІГОРІВНА",))
    assessment = match_person(OKSANA, record)
    assert assessment.band is Band.POSSIBLE
    assert {ReasonCode.PATRONYMIC_SAME, ReasonCode.BIRTH_DATE_UNKNOWN} <= codes(record)


def test_russian_spelling_with_a_different_birth_year_is_weak_and_says_why() -> None:
    record = PersonRecord(
        ("LISHCHINSKAYA, Oksana", "Лищинская Оксана"), ("1968",), frozenset({"RU"})
    )
    assessment = match_person(OKSANA, record)
    assert assessment.band is Band.WEAK
    assert {ReasonCode.BIRTH_DATE_CONFLICT, ReasonCode.COUNTRY_DIFFERS} <= codes(record)


def test_a_different_patronymic_lowers_the_match_even_for_passport_spellings() -> None:
    record = PersonRecord(("ЛІЩИНСЬКА ОКСАНА ВІКТОРІВНА",))
    assert match_person(OKSANA, record).band is Band.WEAK
    assert ReasonCode.PATRONYMIC_DIFFERS in codes(record)


@pytest.mark.parametrize(
    "name", ["ЛІЩИНСЬКА ОЛЕНА ІГОРІВНА", "ОСТАПЧУК ОКСАНА ІГОРІВНА", "Oksana Kovalenko"]
)
def test_one_agreeing_part_does_not_make_up_for_another_that_differs(name: str) -> None:
    assert match_person(OKSANA, PersonRecord((name,))).band is Band.NONE


def test_word_order_and_given_name_equivalents_do_not_matter() -> None:
    olena = PersonQuery((PersonName("Мельник", "Олена"),), None, frozenset())
    assessment = match_person(olena, PersonRecord(("Elena MELNIK",)))
    assert assessment.band is Band.POSSIBLE
    assert ReasonCode.GIVEN_NAME_EQUIVALENT in {reason.code for reason in assessment.reasons}


def test_an_initial_counts_for_less_than_a_full_given_name() -> None:
    initial = match_person(OKSANA, PersonRecord(("O. Lishchynska",)))
    full = match_person(OKSANA, PersonRecord(("Oksana Lishchynska",)))
    assert initial.score < full.score
    assert ReasonCode.GIVEN_NAME_INITIAL in {reason.code for reason in initial.reasons}


def test_a_record_without_names_is_no_match() -> None:
    assessment = match_person(OKSANA, PersonRecord(("", "  ")))
    assert assessment.band is Band.NONE
    assert assessment.reasons == ()


def test_a_single_word_record_is_at_most_half_a_match() -> None:
    assert match_person(OKSANA, PersonRecord(("Lishchynska",))).score == 0.5


@pytest.mark.parametrize(
    ("record_dates", "code"),
    [
        (("1991-04-12",), ReasonCode.BIRTH_DATE_SAME),
        (("1991-04",), ReasonCode.BIRTH_MONTH_SAME),
        (("1991",), ReasonCode.BIRTH_YEAR_SAME),
        (("1968", "1991-04"), ReasonCode.BIRTH_MONTH_SAME),
        (("1991-04-13",), ReasonCode.BIRTH_DATE_CONFLICT),
        (("1991-05",), ReasonCode.BIRTH_DATE_CONFLICT),
        (("1990",), ReasonCode.BIRTH_DATE_CONFLICT),
        ((), ReasonCode.BIRTH_DATE_UNKNOWN),
        (("unknown", "12.04.1991"), ReasonCode.BIRTH_DATE_UNKNOWN),
    ],
)
def test_birth_dates_compare_at_the_records_precision(
    record_dates: tuple[str, ...], code: ReasonCode
) -> None:
    assert compare_birth(date(1991, 4, 12), record_dates).code is code


def test_without_the_subjects_birth_date_nothing_is_compared() -> None:
    assert compare_birth(None, ("1991-04-12",)).code is ReasonCode.BIRTH_DATE_UNKNOWN


NAMES = st.text(
    alphabet="абвгдеєжзиіклмнопрстуфхцчшюяabcdefghiklmnoprstuvyz", min_size=2, max_size=12
)


@given(surname=NAMES, given_name=NAMES, record=st.lists(NAMES, min_size=1, max_size=4))
def test_scores_stay_between_zero_and_one(surname: str, given_name: str, record: list[str]) -> None:
    query = PersonQuery((PersonName(surname, given_name),), date(1990, 1, 1), frozenset({"UA"}))
    assessment = match_person(query, PersonRecord((" ".join(record),), ("1990",)))
    assert 0.0 <= assessment.score <= 1.0


@given(surname=NAMES, given_name=NAMES)
def test_a_person_matches_their_own_name_in_either_order(surname: str, given_name: str) -> None:
    query = PersonQuery((PersonName(surname, given_name),), None, frozenset())
    forwards = match_person(query, PersonRecord((f"{surname} {given_name}",)))
    backwards = match_person(query, PersonRecord((f"{given_name} {surname}",)))
    assert forwards.score == backwards.score == 1.0


SEVERNY = OrgRecord(
    ("Severny Kontur JSC", "АО «Северный контур»"),
    frozenset({"RU-OGRN:1027700000000"}),
    frozenset({"RU"}),
)


def test_an_organisation_in_another_script_and_legal_form_matches_strongly() -> None:
    query = OrgRecord(
        ("АКЦІОНЕРНЕ ТОВАРИСТВО «СЄВЄРНИЙ КОНТУР» (РОСІЙСЬКА ФЕДЕРАЦІЯ)",),
        countries=frozenset({"RU"}),
    )
    assessment = match_org(query, SEVERNY)
    assert assessment.band is Band.STRONG
    assert assessment.matched_name in SEVERNY.names


def test_a_shared_identifier_decides_and_a_different_one_halves_the_score() -> None:
    same = OrgRecord(("Kontur",), frozenset({"RU-OGRN:1027700000000"}))
    other = OrgRecord(("Severny Kontur",), frozenset({"RU-OGRN:1037700000001"}))
    assert match_org(same, SEVERNY).band is Band.STRONG
    assessment = match_org(other, SEVERNY)
    assert assessment.score == 0.5
    assert ReasonCode.IDENTIFIER_DIFFERS in {reason.code for reason in assessment.reasons}


def test_unrelated_organisations_do_not_match() -> None:
    assert match_org(OrgRecord(("ТОВ «Альфа»",)), OrgRecord(("Alpha Group",))).band is Band.NONE
    assert match_org(OrgRecord(("",)), SEVERNY).band is Band.NONE
