from importlib.resources import files
from typing import Any

import pytest
import yaml

from vetlab.core.risk import build_policy
from vetlab.core.search import (
    ENGINES,
    MAX_QUERIES_PER_TEMPLATE,
    Op,
    Part,
    SearchSubject,
    parse_template,
    plan,
    render,
)
from vetlab.errors import ConfigError
from vetlab.settings import load_policy

SUBJECT = SearchSubject(
    native_names=("Тарас Остапчук", "Остапчук Тарас Миколайович"),
    latin_names=("Taras Ostapchuk",),
    surnames=("Остапчук", "Ostapchuk"),
    organisations=("ТОВ «Альтаїр Інжиніринг»",),
    websites=("altair-eng.example",),
    usernames=("tostapchuk",),
)


def rendered(query: str, engine: str, language: str | None = None) -> tuple[str | None, str | None]:
    template = parse_template("t", {"uk": "т", "en": "t"}, query)
    result = render(template.parts, ENGINES[engine], language)
    return result.query, result.declined


def test_templates_are_read_into_operators_and_fields() -> None:
    template = parse_template(
        "x", {"en": "x"}, 'site:{website} "{surname}" intitle:"annual report" filetype:pdf word'
    )
    assert template.parts == (
        Part(Op.SITE, "{website}"),
        Part(Op.PHRASE, "{surname}"),
        Part(Op.INTITLE, "annual report"),
        Part(Op.FILETYPE, "pdf"),
        Part(Op.WORD, "word"),
    )
    assert template.fields == {"website", "surname"}


@pytest.mark.parametrize(
    ("query", "terms", "language", "message"),
    [
        ("", (), None, "has no query"),
        ('"{birth_date}"', (), None, "unknown fields: birth_date"),
        ('"{name}" inurl:cv', (), None, "operator the plans do not offer: inurl:cv"),
        ('"{name}" {term}', (), None, "needs {term} and a list of terms"),
        ('"{name}"', ("fraud",), None, "needs {term} and a list of terms"),
        ('"{name}"', (), "ukr", "two-letter code"),
    ],
)
def test_templates_the_plans_cannot_write_are_refused_when_the_policy_loads(
    query: str, terms: tuple[str, ...], language: str | None, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        parse_template("bad", {"en": "bad"}, query, terms, language)


def test_each_engine_gets_only_the_operators_its_documentation_describes() -> None:
    assert rendered('"Taras Ostapchuk" intitle:report', "google") == (None, "operator:intitle")
    assert rendered('"Taras Ostapchuk" intitle:report', "bing")[0] == (
        '"Taras Ostapchuk" intitle:report'
    )
    assert rendered('"Taras Ostapchuk" filetype:odt', "duckduckgo") == (None, "filetype:odt")
    assert rendered('"Taras Ostapchuk" filetype:pdf', "duckduckgo")[0] is not None
    assert "yandex" not in ENGINES


def test_a_language_limit_is_written_where_the_engine_has_one_and_noted_where_not() -> None:
    template = parse_template("t", {"en": "t"}, '"Тарас Остапчук"')
    by_engine = {e: render(template.parts, ENGINES[e], "uk") for e in ENGINES}
    assert by_engine["bing"].query == '"Тарас Остапчук" language:uk'
    assert by_engine["brave"].query == '"Тарас Остапчук" lang:uk'
    assert by_engine["google"].query == '"Тарас Остапчук"'
    assert by_engine["google"].dropped_language
    assert by_engine["duckduckgo"].dropped_language
    assert by_engine["google"].url == (
        "https://www.google.com/search?q=%22%D0%A2%D0%B0%D1%80%D0%B0%D1%81+"
        "%D0%9E%D1%81%D1%82%D0%B0%D0%BF%D1%87%D1%83%D0%BA%22"
    )


def test_a_plan_writes_one_query_per_combination_with_stable_keys() -> None:
    templates = [
        parse_template("name", {"en": "n"}, '"{name}"'),
        parse_template("site", {"en": "s"}, 'site:{website} "{surname}"'),
        parse_template(
            "adverse", {"en": "a"}, '"{native_name}" {term}', ("шахрайство", "розшук"), "uk"
        ),
        parse_template("handles", {"en": "h"}, '"{username}" "{organisation}"'),
    ]
    first, second = plan(SUBJECT, templates), plan(SUBJECT, templates)
    texts = {t.id: [q.text for q in queries] for t, queries in first.groups}
    assert texts["name"] == [
        '"Тарас Остапчук"',
        '"Остапчук Тарас Миколайович"',
        '"Taras Ostapchuk"',
    ]
    assert texts["site"] == [
        'site:altair-eng.example "Остапчук"',
        'site:altair-eng.example "Ostapchuk"',
    ]
    assert texts["adverse"] == ['"Тарас Остапчук" шахрайство [uk]', '"Тарас Остапчук" розшук [uk]']
    assert texts["handles"] == ['"tostapchuk" "ТОВ «Альтаїр Інжиніринг»"']
    keys = [q.key for _, queries in first.groups for q in queries]
    assert keys == [q.key for _, queries in second.groups for q in queries]
    assert len(set(keys)) == len(keys)
    found = first.find(keys[0])
    assert found is not None
    assert found.text == '"Тарас Остапчук"'
    assert first.find("0" * 16) is None


def test_templates_with_nothing_to_fill_are_left_out_and_long_ones_are_capped() -> None:
    bare = SearchSubject(("Тарас Остапчук",), ("Taras Ostapchuk",), ("Остапчук",))
    templates = [
        parse_template("site", {"en": "s"}, 'site:{website} "{surname}"'),
        parse_template("name", {"en": "n"}, '"{name}" {term}', [f"t{i}" for i in range(50)]),
    ]
    groups = plan(bare, templates).groups
    assert [t.id for t, _ in groups] == ["name"]
    assert len(groups[0][1]) == MAX_QUERIES_PER_TEMPLATE


@pytest.mark.parametrize(
    "value",
    [
        "taras.ostapchuk@mail.example",
        "30.09.1987",
        "1987-09-30",
        "+380 67 123 45 67",
        "АА 123456789",
    ],
)
def test_values_that_look_private_never_reach_a_query(value: str) -> None:
    subject = SearchSubject(("Тарас Остапчук",), (), (), organisations=(value,))
    template = parse_template("org", {"en": "o"}, '"{organisation}"')
    assert plan(subject, [template]).groups == ()


def test_quotes_inside_a_value_cannot_end_the_phrase() -> None:
    subject = SearchSubject((), (), (), organisations=('ТОВ "Альтаїр"',))
    template = parse_template("org", {"en": "o"}, '"{organisation}"')
    ((_, queries),) = plan(subject, [template]).groups
    assert queries[0].text == '"ТОВ Альтаїр"'


def test_the_shipped_policy_has_the_documented_templates() -> None:
    policy = load_policy(None)
    assert [t.id for t in policy.searches] == [
        "name",
        "name_with_employer",
        "surname_on_employer_site",
        "documents",
        "professional_profile",
        "adverse_media_uk",
        "adverse_media_en",
        "username_mentions",
        "website_mentions",
    ]
    assert {"web_search", "domain_records", "online_accounts"} <= set(policy.consent_scopes)


def policy_document(searches: object) -> dict[str, Any]:
    document: dict[str, Any] = yaml.safe_load(
        files("vetlab").joinpath("policy.yaml").read_text(encoding="utf-8")
    )
    return document | {"searches": searches}


@pytest.mark.parametrize(
    ("searches", "message"),
    [
        ("not a list", "searches must be a list"),
        ([{"id": "a", "label": {"uk": "а", "en": "a"}}], "missing \\['query'\\]"),
        (
            [{"id": "A b", "label": {"uk": "а", "en": "a"}, "query": '"{name}"'}],
            "short lower-case identifier",
        ),
        (
            [{"id": "ab", "label": {"uk": "а", "en": "a"}, "query": 5}],
            "query and terms must be text",
        ),
        (
            [
                {
                    "id": "ab",
                    "label": {"uk": "а", "en": "a"},
                    "query": '"{name}" {term}',
                    "terms": [1],
                }
            ],
            "query and terms must be text",
        ),
        (
            [{"id": "ab", "label": {"uk": "а", "en": "a"}, "query": '"{name}"', "language": 7}],
            "two-letter code",
        ),
        (
            [{"id": "ab", "label": {"uk": "а", "en": "a"}, "query": '"{name}"', "extra": 1}],
            "unknown \\['extra'\\]",
        ),
        (
            [
                {"id": "ab", "label": {"uk": "а", "en": "a"}, "query": '"{name}"'},
                {"id": "ab", "label": {"uk": "а", "en": "a"}, "query": '"{surname}"'},
            ],
            "unique ids",
        ),
    ],
)
def test_a_policy_with_broken_searches_does_not_load(searches: object, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        build_policy(policy_document(searches))
