"""Risk policy and the likelihood-by-impact matrix.

The policy is data (`policy.yaml`): which risk categories exist, the level each cell of the
5x5 matrix gives, how each level should be handled, how reliable each source is and which
countries count as hostile states. It is validated as it is loaded, so a typo in the file
stops the program with the key's name instead of quietly changing a candidate's rating.
"""

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from vetlab.core.grading import Reliability
from vetlab.core.search import Template, parse_template
from vetlab.errors import ConfigError

SCALE = range(1, 6)


@dataclass(frozen=True)
class Label:
    uk: str
    en: str

    def get(self, language: str) -> str:
        return self.uk if language == "uk" else self.en


@dataclass(frozen=True)
class Level:
    id: str
    label: Label
    handling: Label


@dataclass(frozen=True)
class Category:
    id: str
    label: Label
    likelihood: int  # defaults for findings drafted from screening results
    impact: int


@dataclass(frozen=True)
class SourcePolicy:
    id: str
    label: Label
    reliability: Reliability
    consent_scope: str


@dataclass(frozen=True)
class Policy:
    levels: tuple[Level, ...]  # lowest first
    matrix: tuple[tuple[str, ...], ...]  # [likelihood - 1][impact - 1] -> level id
    categories: Mapping[str, Category]
    sources: Mapping[str, SourcePolicy]
    consent_scopes: Mapping[str, Label]
    hostile_states: frozenset[str]
    searches: tuple[Template, ...] = ()

    def level(self, likelihood: int, impact: int) -> Level:
        if likelihood not in SCALE or impact not in SCALE:
            raise ConfigError(f"likelihood {likelihood} and impact {impact} must be 1 to 5")
        return self.level_by_id(self.matrix[likelihood - 1][impact - 1])

    def level_by_id(self, level_id: str) -> Level:
        for level in self.levels:
            if level.id == level_id:
                return level
        raise ConfigError(f"unknown risk level {level_id!r}")

    def category(self, category_id: str) -> Category:
        try:
            return self.categories[category_id]
        except KeyError:
            raise ConfigError(f"unknown risk category {category_id!r}") from None

    def source(self, source_id: str) -> SourcePolicy:
        try:
            return self.sources[source_id]
        except KeyError:
            raise ConfigError(f"source {source_id!r} is not in the policy") from None


@dataclass(frozen=True)
class RatedFinding:
    category: str
    likelihood: int
    impact: int


@dataclass(frozen=True)
class RiskSummary:
    overall: Level | None  # None when there are no findings
    by_level: Mapping[str, int]
    cells: Mapping[tuple[int, int], int]  # (likelihood, impact) -> number of findings


def summarize(policy: Policy, findings: Iterable[RatedFinding]) -> RiskSummary:
    findings = list(findings)
    rank = {level.id: index for index, level in enumerate(policy.levels)}
    levels = [policy.level(f.likelihood, f.impact) for f in findings]
    overall = max(levels, key=lambda level: rank[level.id]) if levels else None
    by_level = Counter(level.id for level in levels)
    cells = Counter((f.likelihood, f.impact) for f in findings)
    return RiskSummary(
        overall=overall,
        by_level={level.id: by_level.get(level.id, 0) for level in policy.levels},
        cells=dict(cells),
    )


def build_policy(document: Mapping[str, object]) -> Policy:
    """Validate a parsed policy document and build the policy from it."""
    _expect_keys(
        document,
        {
            "version",
            "levels",
            "matrix",
            "categories",
            "sources",
            "consent_scopes",
            "hostile_states",
            "searches",
        },
        "policy",
    )
    if document["version"] != 1:
        raise ConfigError(f"policy version {document['version']!r} is not supported (expected 1)")
    levels = tuple(_level(item) for item in _sequence(document["levels"], "levels"))
    if len({level.id for level in levels}) != len(levels) or not levels:
        raise ConfigError("levels must be a non-empty list with unique ids")
    matrix = _matrix(document["matrix"], {level.id for level in levels})
    scopes = {
        key: _label(value, f"consent_scopes.{key}")
        for key, value in _mapping(document["consent_scopes"], "consent_scopes").items()
    }
    categories = {
        key: _category(key, value)
        for key, value in _mapping(document["categories"], "categories").items()
    }
    sources = {
        key: _source(key, value, scopes)
        for key, value in _mapping(document["sources"], "sources").items()
    }
    hostile = _sequence(document["hostile_states"], "hostile_states")
    if not all(isinstance(code, str) and len(code) == 2 and code.isupper() for code in hostile):
        raise ConfigError("hostile_states must be ISO 3166-1 alpha-2 codes such as RU")
    searches = tuple(
        _search(item, index)
        for index, item in enumerate(_sequence(document["searches"], "searches"))
    )
    if len({template.id for template in searches}) != len(searches):
        raise ConfigError("searches must have unique ids")
    return Policy(
        levels, matrix, categories, sources, scopes, frozenset(map(str, hostile)), searches
    )


def _search(item: object, index: int) -> Template:
    where = f"searches[{index}]"
    data = _mapping(item, where)
    allowed = {"id", "label", "query", "terms", "language"}
    _expect_keys(data, {key for key in allowed if key in data} | {"id", "label", "query"}, where)
    terms = _sequence(data.get("terms", []), f"{where}.terms")
    identifier, query, language = data["id"], data["query"], data.get("language")
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,39}", identifier):
        raise ConfigError(f"{where}.id must be a short lower-case identifier")
    if not isinstance(query, str) or not all(isinstance(term, str) and term for term in terms):
        raise ConfigError(f"{where}: query and terms must be text")
    if language is not None and not isinstance(language, str):
        raise ConfigError(f"{where}.language must be a two-letter code")
    label = _label(data["label"], f"{where}.label")
    return parse_template(
        identifier,
        {"uk": label.uk, "en": label.en},
        query,
        [str(term) for term in terms],
        language,
    )


def _level(item: object) -> Level:
    data = _mapping(item, "levels[]")
    _expect_keys(data, {"id", "label", "handling"}, "levels[]")
    return Level(
        str(data["id"]), _label(data["label"], "label"), _label(data["handling"], "handling")
    )


def _category(key: str, item: object) -> Category:
    where = f"categories.{key}"
    data = _mapping(item, where)
    _expect_keys(data, {"label", "likelihood", "impact"}, where)
    return Category(
        key,
        _label(data["label"], f"{where}.label"),
        _scale_value(data["likelihood"], f"{where}.likelihood"),
        _scale_value(data["impact"], f"{where}.impact"),
    )


def _scale_value(value: object, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value not in SCALE:
        raise ConfigError(f"{where} must be a whole number from 1 to 5")
    return value


def _source(key: str, item: object, scopes: Mapping[str, Label]) -> SourcePolicy:
    data = _mapping(item, f"sources.{key}")
    _expect_keys(data, {"label", "reliability", "consent_scope"}, f"sources.{key}")
    try:
        reliability = Reliability(str(data["reliability"]))
    except ValueError:
        raise ConfigError(f"sources.{key}.reliability must be a letter A to F") from None
    scope = str(data["consent_scope"])
    if scope not in scopes:
        raise ConfigError(f"sources.{key}.consent_scope {scope!r} is not in consent_scopes")
    return SourcePolicy(key, _label(data["label"], f"sources.{key}.label"), reliability, scope)


def _matrix(item: object, level_ids: set[str]) -> tuple[tuple[str, ...], ...]:
    rows = _sequence(item, "matrix")
    if len(rows) != 5 or any(len(_sequence(row, "matrix row")) != 5 for row in rows):
        raise ConfigError("matrix must have 5 rows (likelihood 1-5) of 5 levels (impact 1-5)")
    matrix = tuple(tuple(str(cell) for cell in _sequence(row, "matrix row")) for row in rows)
    unknown = {cell for row in matrix for cell in row} - level_ids
    if unknown:
        raise ConfigError(f"matrix names unknown levels: {sorted(unknown)}")
    return matrix


def _label(item: object, where: str) -> Label:
    data = _mapping(item, where)
    _expect_keys(data, {"uk", "en"}, where)
    uk, en = data["uk"], data["en"]
    if not isinstance(uk, str) or not isinstance(en, str) or not uk.strip() or not en.strip():
        raise ConfigError(f"{where}: uk and en must be non-empty text")
    return Label(uk, en)


def _mapping(item: object, where: str) -> Mapping[str, object]:
    if not isinstance(item, Mapping):
        raise ConfigError(f"{where} must be a mapping")
    return item


def _sequence(item: object, where: str) -> Sequence[object]:
    if not isinstance(item, list):
        raise ConfigError(f"{where} must be a list")
    return item


def _expect_keys(data: Mapping[str, object], expected: set[str], where: str) -> None:
    missing = expected - set(data)
    unknown = set(data) - expected
    if missing or unknown:
        details = []
        if missing:
            details.append(f"missing {sorted(missing)}")
        if unknown:
            details.append(f"unknown {sorted(unknown)}")
        raise ConfigError(f"{where}: {', '.join(details)}")
