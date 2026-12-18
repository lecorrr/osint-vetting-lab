import pytest
from hypothesis import given
from hypothesis import strategies as st

from vetlab.core.countries import country_code, country_in
from vetlab.core.names import father_group, father_stem, given_name_group, is_patronymic
from vetlab.core.orgs import org_country, org_key
from vetlab.core.translit import has_cyrillic, romanize_uk, skeleton, skeleton_tokens

CYRILLIC = st.text(
    alphabet="абвгґдеєжзиіїйклмнопрстуфхцчшщьюяАБВГҐДЕЄЖЗИІЇЙКЛМНОПРСТУФХЦЧШЩЮЯ '-", max_size=40
)


@pytest.mark.parametrize(
    ("ukrainian", "latin"),
    [
        # Examples from the 2010 resolution's own table.
        ("Алушта", "Alushta"),
        ("Згорани", "Zghorany"),
        ("Розгон", "Rozghon"),
        ("Єнакієве", "Yenakiieve"),
        ("Їжакевич", "Yizhakevych"),
        ("Кадиївка", "Kadyivka"),
        ("Йосипівка", "Yosypivka"),
        ("Стрий", "Stryi"),
        ("Юрій", "Yurii"),
        ("Корюківка", "Koriukivka"),
        ("Яготин", "Yahotyn"),
        ("Костянтин", "Kostiantyn"),
        ("Знам'янка", "Znamianka"),
        ("Щербухи", "Shcherbukhy"),
        ("Гоща", "Hoshcha"),
        ("Ґалаґан", "Galagan"),
        ("Рівне", "Rivne"),
    ],
)
def test_romanisation_follows_the_2010_resolution(ukrainian: str, latin: str) -> None:
    assert romanize_uk(ukrainian) == latin


def test_romanisation_keeps_capitals_and_leaves_latin_alone() -> None:
    assert romanize_uk("ОСТАПЧУК Тарас, ID 42") == "OSTAPCHUK Taras, ID 42"
    assert romanize_uk("Brightline Ledger Inc.") == "Brightline Ledger Inc."


@pytest.mark.parametrize(
    "spellings",
    [
        ("Ліщинська", "Лищинская", "Lishchinskaya", "Lischinskaya", "LISHCHYNSKA"),
        ("Остапчук", "Ostapchuk", "OSTAPCHUK"),
        ("Сєвєрний", "Северный", "Severny"),
        ("Юлія", "Julia", "Yuliia"),
        ("Віктор", "Виктор", "Victor", "Viktor"),
        ("Коваль-Гнатюк", "KOVAL-HNATIUK"),
    ],
)
def test_spellings_of_one_name_share_a_skeleton(spellings: tuple[str, ...]) -> None:
    assert len({skeleton(spelling) for spelling in spellings}) == 1


@given(CYRILLIC)
def test_romanised_text_has_no_cyrillic_and_romanising_again_changes_nothing(text: str) -> None:
    latin = romanize_uk(text)
    assert not has_cyrillic(latin)
    assert romanize_uk(latin) == latin


@given(CYRILLIC)
def test_skeleton_is_plain_ascii_and_ignores_case_and_romanisation(text: str) -> None:
    folded = skeleton(text)
    assert folded == skeleton(text.upper()) == skeleton(romanize_uk(text))
    assert all("a" <= char <= "z" or char == " " for char in folded)
    assert folded.split() == skeleton_tokens(text)


@pytest.mark.parametrize(
    "names",
    [
        ("Олена", "Елена", "Helen", "Olena"),
        ("Микола", "Николай", "Nicholas"),
        ("Сергій", "Сергей", "Serhiy"),
        ("Ганна", "Анна", "Hanna"),
    ],
)
def test_given_name_equivalents_share_a_group(names: tuple[str, ...]) -> None:
    groups = {given_name_group(skeleton(name)) for name in names}
    assert len(groups) == 1
    assert None not in groups


def test_an_unlisted_given_name_has_no_group() -> None:
    assert given_name_group(skeleton("Тарас")) is None


@pytest.mark.parametrize(
    ("ukrainian", "russian"),
    [
        ("Андрійович", "Андреевич"),
        ("Миколайович", "Николаевич"),
        ("Ігорівна", "Игоревна"),
        ("Сергіївна", "Сергеевна"),
        ("Юрійович", "Юрьевич"),
        ("Олександрович", "Александрович"),
    ],
)
def test_patronymics_from_one_fathers_name_agree(ukrainian: str, russian: str) -> None:
    folded_uk, folded_ru = skeleton(ukrainian), skeleton(russian)
    assert is_patronymic(folded_uk)
    assert is_patronymic(folded_ru)
    assert father_group(folded_uk) is not None
    assert father_group(folded_uk) == father_group(folded_ru)


def test_a_patronymic_from_an_unlisted_name_still_has_a_stem() -> None:
    assert father_stem(skeleton("Тарасович")) == "taras"
    assert father_group(skeleton("Тарасович")) is None


@pytest.mark.parametrize("word", ["Остапчук", "Савчин", "Оксана", "Kovalenko"])
def test_surnames_and_given_names_are_not_patronymics(word: str) -> None:
    assert not is_patronymic(skeleton(word))


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("АКЦІОНЕРНЕ ТОВАРИСТВО «СЄВЄРНИЙ КОНТУР» (РОСІЙСЬКА ФЕДЕРАЦІЯ)", "Severny Kontur JSC"),
        ("ТОВ «ДАТА ВЕКТОР»", 'Товариство з обмеженою відповідальністю "Дата Вектор"'),
        ("Northgate Signals Ltd", "NORTHGATE SIGNALS LIMITED"),
    ],
)
def test_legal_forms_quotes_and_country_notes_do_not_change_the_key(
    first: str, second: str
) -> None:
    assert org_key(first) == org_key(second)


def test_a_name_that_is_only_a_legal_form_keeps_its_words() -> None:
    assert org_key("LLC") == skeleton("LLC") != ""


def test_country_notes_are_read_from_organisation_names() -> None:
    assert org_country("ТОВ «КАРАТ» (РЕСПУБЛІКА БІЛОРУСЬ)") == "BY"
    assert org_country("ТОВ «РОСІЙСЬКИЙ ПРОВУЛОК»") is None
    assert country_in("registered in the Russian Federation and Cyprus") == "RU"


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("Україна", "UA"),
        ("РОСІЙСЬКА ФЕДЕРАЦІЯ", "RU"),
        ("ua", "UA"),
        ("Об’єднані Арабські Емірати", "AE"),
        ("Атлантида", None),
    ],
)
def test_country_names_map_to_iso_codes(name: str, code: str | None) -> None:
    assert country_code(name) == code
