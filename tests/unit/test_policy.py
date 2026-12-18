import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from vetlab.core.grading import Credibility, Grade, Reliability, suggest_credibility
from vetlab.core.identifiers import (
    edrpou_check_digit,
    is_valid_edrpou,
    normalize_edrpou,
    normalize_uk_company_number,
)
from vetlab.core.model import Band
from vetlab.core.risk import RatedFinding, build_policy, summarize
from vetlab.errors import ConfigError, InvalidInputError

POLICY_FILE = Path(__file__).resolve().parents[2] / "src" / "vetlab" / "policy.yaml"


@pytest.fixture
def document() -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(POLICY_FILE.read_text(encoding="utf-8"))
    return loaded


def test_the_shipped_policy_is_valid(document: dict[str, Any]) -> None:
    policy = build_policy(document)
    assert [level.id for level in policy.levels] == ["low", "medium", "high", "critical"]
    assert policy.level(5, 5).id == "critical"
    assert policy.level(1, 1).id == "low"
    assert policy.source("ua_edr").reliability is Reliability.USUALLY_RELIABLE
    assert policy.hostile_states == {"RU", "BY", "IR", "KP"}


def test_the_overall_rating_is_the_highest_level_found(document: dict[str, Any]) -> None:
    policy = build_policy(document)
    summary = summarize(
        policy,
        [
            RatedFinding("identity", 2, 2),
            RatedFinding("sanctions", 4, 5),
            RatedFinding("pep", 4, 5),
        ],
    )
    assert summary.overall is not None
    assert summary.overall.id == "critical"
    assert summary.by_level == {"low": 1, "medium": 0, "high": 0, "critical": 2}
    assert summary.cells == {(2, 2): 1, (4, 5): 2}


def test_no_findings_give_no_overall_rating(document: dict[str, Any]) -> None:
    summary = summarize(build_policy(document), [])
    assert summary.overall is None
    assert set(summary.by_level.values()) == {0}


def change(document: dict[str, Any], path: str, value: object) -> dict[str, Any]:
    changed = copy.deepcopy(document)
    *parents, last = path.split(".")
    target: Any = changed
    for key in parents:
        target = target[int(key)] if key.isdigit() else target[key]
    if value is DELETE:
        del target[last]
    else:
        target[int(last) if last.isdigit() else last] = value
    return changed


DELETE = object()


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        ("version", 2, "version 2"),
        ("colour", "red", "unknown \\['colour'\\]"),
        ("hostile_states", DELETE, "missing \\['hostile_states'\\]"),
        ("matrix.0.0", "severe", "unknown levels"),
        ("matrix.4", ["low"], "5 rows"),
        ("categories.pep.impact", 6, "categories.pep.impact"),
        ("categories.pep.likelihood", True, "categories.pep.likelihood"),
        ("sources.ua_edr.reliability", "Z", "letter A to F"),
        ("sources.ua_edr.consent_scope", "everything", "not in consent_scopes"),
        ("levels.0.label", {"uk": "", "en": "Low"}, "non-empty"),
        ("hostile_states", ["Russia"], "alpha-2"),
        ("levels", [], "non-empty"),
        ("categories", [], "must be a mapping"),
    ],
)
def test_a_broken_policy_is_refused_with_its_key_named(
    document: dict[str, Any], path: str, value: object, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        build_policy(change(document, path, value))


def test_unknown_names_and_values_outside_the_scale_are_refused(document: dict[str, Any]) -> None:
    policy = build_policy(document)
    with pytest.raises(ConfigError, match="likelihood 0"):
        policy.level(0, 3)
    with pytest.raises(ConfigError, match="unknown risk category"):
        policy.category("gossip")
    with pytest.raises(ConfigError, match="not in the policy"):
        policy.source("rumours")
    with pytest.raises(ConfigError, match="unknown risk level"):
        policy.level_by_id("apocalyptic")


@pytest.mark.parametrize("text", ["B2", "a1", "F6"])
def test_grades_read_and_print_as_a_letter_and_a_digit(text: str) -> None:
    assert str(Grade.parse(text)) == text.upper()


@pytest.mark.parametrize("text", ["G1", "B7", "B", "B22", "2B"])
def test_impossible_grades_are_refused(text: str) -> None:
    with pytest.raises(InvalidInputError, match="letter A-F and a digit 1-6"):
        Grade.parse(text)


@pytest.mark.parametrize(
    ("band", "sources", "credibility"),
    [
        (Band.STRONG, 2, Credibility.CONFIRMED),
        (Band.STRONG, 1, Credibility.PROBABLY_TRUE),
        (Band.POSSIBLE, 2, Credibility.PROBABLY_TRUE),
        (Band.POSSIBLE, 1, Credibility.POSSIBLY_TRUE),
        (Band.WEAK, 3, Credibility.DOUBTFUL),
        (Band.NONE, 1, Credibility.CANNOT_BE_JUDGED),
    ],
)
def test_suggested_credibility_follows_the_match_and_corroboration(
    band: Band, sources: int, credibility: Credibility
) -> None:
    assert suggest_credibility(band, sources) is credibility


@pytest.mark.parametrize("code", ["14360570", "00032129", "40075815", "20077720", "21560045"])
def test_published_edrpou_codes_pass_the_check_digit(code: str) -> None:
    assert is_valid_edrpou(code)


def test_a_wrong_check_digit_or_shape_fails() -> None:
    assert not is_valid_edrpou("14360571")
    assert not is_valid_edrpou("1436057")
    with pytest.raises(ValueError, match="8 digits"):
        edrpou_check_digit("ABCDEFGH")


def test_register_numbers_are_normalised() -> None:
    assert normalize_edrpou("3212 345") == "03212345"
    assert normalize_edrpou("123456789") is None
    assert normalize_edrpou("n/a") is None
    assert normalize_uk_company_number("4827") == "00004827"
    assert normalize_uk_company_number("zz482913") == "ZZ482913"
    assert normalize_uk_company_number("ZZ-482913") is None
