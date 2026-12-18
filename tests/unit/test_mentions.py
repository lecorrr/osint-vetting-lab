from datetime import date

import pytest

from vetlab.core.mentions import (
    assess_text,
    find_org,
    find_person,
    is_form_of,
    search_stem,
    snippet,
)
from vetlab.core.model import Band, PersonName, PersonQuery, ReasonCode
from vetlab.core.translit import skeleton

TARAS = PersonQuery(
    (PersonName("Остапчук", "Тарас", "Миколайович"), PersonName("Ostapchuk", "Taras")),
    date(1987, 9, 30),
    frozenset({"UA"}),
)
OKSANA = PersonQuery(
    (PersonName("Ліщинська", "Оксана", "Ігорівна"), PersonName("Lishchynska", "Oksana")),
    date(1991, 4, 12),
    frozenset({"UA"}),
)
BOREI = ("ТОВ «БОРЕЙ ТЕХПОСТАЧ»",)


@pytest.mark.parametrize(
    "text",
    [
        "Тарас Остапчук відмовився від коментарів.",
        "Частка Тараса Остапчука становить 35%.",
        "Зустріч з Тарасом Остапчуком перенесли.",
        "Остапчук Тарас Миколайович, інженер.",
        "Taras Ostapchuk declined to comment.",
        "OSTAPCHUK, Taras, engineer",
    ],
)
def test_the_full_name_is_found_in_any_grammatical_case(text: str) -> None:
    mention = find_person(text, TARAS)
    assert mention is not None
    assert mention.assessment.band is Band.POSSIBLE
    assert mention.assessment.reasons[0].code is ReasonCode.NAME_IN_TEXT


@pytest.mark.parametrize(
    "text",
    [
        "Дякуємо Оксані Ліщинській за доповідь.",
        "Доповідь Оксани Ліщинської зібрала залу.",
        "Oksana Lishchynska spoke first.",
    ],
)
def test_feminine_surnames_are_found_in_their_own_cases(text: str) -> None:
    assert find_person(text, OKSANA) is not None


@pytest.mark.parametrize(
    "text",
    [
        "Ігор Остапчук продає осцилограф.",  # the same surname, another first name
        "Тарас Остапенко шукає роботу.",  # a near-miss surname
        "Пишіть Андрію Ліщинському.",  # the masculine form, another first name
        "Остапчук виступив на зборах.",  # a surname alone is not a mention
        "Тарас прийшов. Потім довго говорили про все. Остапчук пішов.",  # too far apart
    ],
)
def test_namesakes_and_lone_surnames_are_not_mentions(text: str) -> None:
    assert find_person(text, TARAS) is None
    assert find_person(text, OKSANA) is None


def test_a_surname_with_an_initial_is_only_a_weak_mention() -> None:
    mention = find_person("Т. Остапчук, дякую за консультацію!", TARAS)
    assert mention is not None
    assert mention.assessment.band is Band.WEAK
    assert mention.assessment.reasons[0].code is ReasonCode.SURNAME_AND_INITIAL_IN_TEXT
    assert find_person("І. Остапчук, дякую!", TARAS) is None


def test_a_confirmed_company_in_the_same_text_makes_the_mention_strong() -> None:
    text = "Кажуть, Тарас Остапчук постачає мікросхеми через Борей Техпостач."
    mention = find_person(text, TARAS, BOREI)
    assert mention is not None
    assert mention.assessment.band is Band.STRONG
    codes = [reason.code for reason in mention.assessment.reasons]
    assert codes == [ReasonCode.NAME_IN_TEXT, ReasonCode.KNOWN_ORG_IN_TEXT]
    assert mention.assessment.reasons[1].values == {"record": "Борей Техпостач"}


def test_an_organisation_is_found_without_its_legal_form_or_quotes() -> None:
    mention = find_org("Компанія ТОВ «Борей Техпостач» уклала договір", BOREI)
    assert mention is not None
    assert mention.assessment.matched_name == "Борей Техпостач"
    assert find_org("Борей Енерго уклав договір", BOREI) is None


def test_the_source_s_own_search_counts_when_the_title_does_not_show_the_name() -> None:
    title = "Supplier with a Russian co-founder won a tender"
    assert assess_text(title, TARAS, ()) is None
    found = assess_text(title, TARAS, (), ("Taras Ostapchuk", "person"))
    assert found is not None
    assert (found.target, found.mention.assessment.band) == ("person", Band.POSSIBLE)
    assert found.mention.assessment.reasons[0].values == {"query": "Taras Ostapchuk"}
    org = assess_text("Борей Техпостач виграв тендер", TARAS, BOREI)
    assert org is not None
    assert org.target == "organisation"


@pytest.mark.parametrize(
    ("surname", "stem"),
    [
        ("Ліщинська", "Ліщинськ"),
        ("Ліщинський", "Ліщинськ"),
        ("Остапчук", "Остапчук"),
        ("Коваленко", "Коваленк"),
        ("Lishchynska", "Lishchynsk"),
        ("Бой", "Бой"),
    ],
)
def test_channel_searches_use_the_part_every_case_keeps(surname: str, stem: str) -> None:
    assert search_stem(surname) == stem


def test_forms_are_endings_on_the_name_and_not_other_words() -> None:
    assert is_form_of(skeleton("Остапчука"), skeleton("Остапчук"))
    assert not is_form_of(skeleton("Остапенко"), skeleton("Остапчук"))
    assert is_form_of("ostapchuk", "ostapchuk")


def test_snippets_keep_whole_words_and_mark_what_was_cut() -> None:
    text = "слово " * 50 + "Тарас Остапчук" + " інше" * 50
    start = text.index("Тарас")
    shown = snippet(text, start, start + len("Тарас Остапчук"))
    assert shown.startswith("... слово")
    assert shown.endswith("інше ...")
    assert "Тарас Остапчук" in shown
    assert snippet("коротко", 0, 7) == "коротко"
