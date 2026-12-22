"""Search plans: the web searches an analyst runs by hand, written for each engine.

The program does not query search engines itself: their terms forbid automated queries,
and the analyst reads the results anyway. It writes the queries instead, from the
templates in the vetting policy, for each name spelling, stated employer, website and
username, and in each engine's own syntax. An engine is offered a query only with the
operators its documentation describes; when it lacks one the query needs, the plan says
so rather than sending a query the engine would read differently.

Only names, employers, websites and usernames go into a query. Birth dates, email
addresses, phone numbers and document numbers never do: a search engine keeps what it is
asked, and the person being vetted did not publish those to be searched for. Yandex is not
offered: it is under Ukrainian sanctions (decree 133/2017).
"""

import hashlib
import itertools
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import quote_plus

from vetlab.errors import ConfigError

MAX_QUERIES_PER_TEMPLATE = 40
FIELDS = frozenset(
    {"name", "native_name", "latin_name", "surname", "organisation", "website", "username", "term"}
)
_TOKEN = re.compile(r'(?:[a-z]+:)?"[^"]*"|\S+')
_FIELD = re.compile(r"\{([a-z_]+)\}")
# Values that look like private data are never put into a query, whatever field they are in.
_PRIVATE = (
    re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+"),  # an email address
    re.compile(r"\d{1,4}[./-]\d{1,2}[./-]\d{1,4}"),  # a date
    re.compile(r"(?:\+?\d[\s-]?){7,}"),  # a phone or document number
)


class Op(StrEnum):
    PHRASE = "phrase"
    WORD = "word"
    SITE = "site"
    FILETYPE = "filetype"
    INTITLE = "intitle"


_PREFIXES = {"site:": Op.SITE, "filetype:": Op.FILETYPE, "intitle:": Op.INTITLE}


@dataclass(frozen=True)
class Engine:
    id: str
    label: str
    search_url: str  # with {query}
    operators: frozenset[Op]  # as the engine's documentation describes them
    docs: str
    filetypes: frozenset[str] | None = None  # None: any the engine indexes
    language: str | None = None  # the operator that limits results to a language


ENGINES: Mapping[str, Engine] = {
    engine.id: engine
    for engine in (
        Engine(
            "google",
            "Google",
            "https://www.google.com/search?q={query}",
            frozenset({Op.PHRASE, Op.WORD, Op.SITE, Op.FILETYPE}),
            "https://support.google.com/websearch/answer/2466433",
        ),
        Engine(
            "bing",
            "Bing",
            "https://www.bing.com/search?q={query}",
            frozenset({Op.PHRASE, Op.WORD, Op.SITE, Op.FILETYPE, Op.INTITLE}),
            "https://support.microsoft.com/en-us/bing/advanced-search-keywords",
            language="language:",
        ),
        Engine(
            "duckduckgo",
            "DuckDuckGo",
            "https://duckduckgo.com/?q={query}",
            frozenset({Op.PHRASE, Op.WORD, Op.SITE, Op.FILETYPE, Op.INTITLE}),
            "https://duckduckgo.com/duckduckgo-help-pages/results/syntax",
            filetypes=frozenset({"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "html"}),
        ),
        Engine(
            "brave",
            "Brave Search",
            "https://search.brave.com/search?q={query}",
            frozenset({Op.PHRASE, Op.WORD, Op.SITE, Op.FILETYPE, Op.INTITLE}),
            "https://safe.search.brave.com/help/operators",
            language="lang:",
        ),
    )
}


@dataclass(frozen=True)
class Part:
    op: Op
    value: str  # may hold {field} placeholders until the plan fills them in


@dataclass(frozen=True)
class Template:
    id: str
    label: Mapping[str, str]  # by language code
    parts: tuple[Part, ...]
    terms: tuple[str, ...] = ()
    language: str | None = None  # ISO 639-1; limits results where the engine can

    @property
    def fields(self) -> frozenset[str]:
        return frozenset(name for part in self.parts for name in _FIELD.findall(part.value))


def parse_template(
    id: str,
    label: Mapping[str, str],
    query: str,
    terms: Sequence[str] = (),
    language: str | None = None,
) -> Template:
    """A template from the policy file, checked when the policy loads."""
    parts = tuple(_part(token, id) for token in _TOKEN.findall(query))
    template = Template(id, dict(label), parts, tuple(terms), language)
    unknown = template.fields - FIELDS
    if not parts:
        raise ConfigError(f"search template {id!r} has no query")
    if unknown:
        raise ConfigError(
            f"search template {id!r} uses unknown fields: {', '.join(sorted(unknown))}"
        )
    if ("term" in template.fields) != bool(terms):
        raise ConfigError(f"search template {id!r} needs {{term}} and a list of terms together")
    if language is not None and not re.fullmatch(r"[a-z]{2}", language):
        raise ConfigError(f"search template {id!r}: language must be a two-letter code")
    return template


def _part(token: str, template: str) -> Part:
    if token.startswith('"'):
        return Part(Op.PHRASE, token.strip('"'))
    for prefix, op in _PREFIXES.items():
        if token.startswith(prefix):
            return Part(op, token.removeprefix(prefix).strip('"'))
    if re.match(r"[a-z]+:", token):
        raise ConfigError(
            f"search template {template!r} uses an operator the plans do not offer: {token}"
        )
    return Part(Op.WORD, token)


@dataclass(frozen=True)
class SearchSubject:
    """What the plan may search for. There is deliberately no field for anything else."""

    native_names: tuple[str, ...]  # given name and surname, both orders
    latin_names: tuple[str, ...]
    surnames: tuple[str, ...]
    organisations: tuple[str, ...] = ()
    websites: tuple[str, ...] = ()
    usernames: tuple[str, ...] = ()

    def values(self, field: str, template: Template) -> tuple[str, ...]:
        by_field = {
            "name": self.native_names + self.latin_names,
            "native_name": self.native_names[:1],
            "latin_name": self.latin_names[:1],
            "surname": self.surnames,
            "organisation": self.organisations,
            "website": self.websites,
            "username": self.usernames,
            "term": template.terms,
        }
        cleaned = (_clean(value) for value in by_field[field])
        return tuple(dict.fromkeys(value for value in cleaned if value))


def _clean(value: str) -> str:
    """Quotes would end the phrase a value sits in; private-looking values are dropped."""
    text = " ".join(value.replace('"', " ").split())
    return "" if any(pattern.search(text) for pattern in _PRIVATE) else text


@dataclass(frozen=True)
class Rendered:
    engine: str
    query: str | None  # None when the engine is not offered this query
    url: str | None
    declined: str | None = None  # why not: "operator:intitle", "filetype:odt"
    dropped_language: bool = False  # the engine cannot limit results to the language


@dataclass(frozen=True)
class PlannedQuery:
    key: str  # stable while the case's data is unchanged; the search log refers to it
    template: str
    text: str  # in the common syntax, for reading and for the log
    renderings: tuple[Rendered, ...]


@dataclass(frozen=True)
class SearchPlan:
    groups: tuple[tuple[Template, tuple[PlannedQuery, ...]], ...]

    def find(self, key: str) -> PlannedQuery | None:
        return next(
            (query for _, queries in self.groups for query in queries if query.key == key), None
        )


def plan(subject: SearchSubject, templates: Sequence[Template]) -> SearchPlan:
    groups = []
    for template in templates:
        fields = sorted(template.fields)
        choices = [subject.values(field, template) for field in fields]
        queries: dict[str, PlannedQuery] = {}
        for combination in itertools.islice(itertools.product(*choices), MAX_QUERIES_PER_TEMPLATE):
            filled = dict(zip(fields, combination, strict=True))
            parts = tuple(Part(part.op, _fill(part.value, filled)) for part in template.parts)
            text = " ".join(_syntax(part) for part in parts)
            if template.language:
                text += f" [{template.language}]"
            key = hashlib.sha256(f"{template.id}\n{text}".encode()).hexdigest()[:16]
            renderings = tuple(
                render(parts, engine, template.language) for engine in ENGINES.values()
            )
            queries.setdefault(key, PlannedQuery(key, template.id, text, renderings))
        if queries:
            groups.append((template, tuple(queries.values())))
    return SearchPlan(tuple(groups))


def render(parts: Sequence[Part], engine: Engine, language: str | None = None) -> Rendered:
    """The query in one engine's syntax, or why the engine is not offered it."""
    for part in parts:
        if part.op not in engine.operators:
            return Rendered(engine.id, None, None, f"operator:{part.op.value}")
        if part.op is Op.FILETYPE and engine.filetypes and part.value not in engine.filetypes:
            return Rendered(engine.id, None, None, f"filetype:{part.value}")
    pieces = [_syntax(part) for part in parts]
    dropped = False
    if language:
        if engine.language:
            pieces.append(f"{engine.language}{language}")
        else:
            dropped = True
    query = " ".join(pieces)
    url = engine.search_url.format(query=quote_plus(query))
    return Rendered(engine.id, query, url, None, dropped)


def _fill(value: str, filled: Mapping[str, str]) -> str:
    return _FIELD.sub(lambda found: filled[found.group(1)], value)


def _syntax(part: Part) -> str:
    match part.op:
        case Op.PHRASE:
            return f'"{part.value}"'
        case Op.WORD:
            return part.value
        case _:
            value = f'"{part.value}"' if " " in part.value else part.value
            return f"{part.op.value}:{value}"
