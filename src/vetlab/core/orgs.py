"""Organisation names: legal forms, quotes and country notes removed before comparing.

"АКЦІОНЕРНЕ ТОВАРИСТВО «СЄВЄРНИЙ КОНТУР» (РОСІЙСЬКА ФЕДЕРАЦІЯ)", "АО «Северный контур»"
and "Severny Kontur JSC" are one company to a person reading them. `org_key` makes them
one string for the matcher.
"""

import re
from functools import cache

from vetlab.core.countries import country_in
from vetlab.core.translit import skeleton_tokens

LEGAL_FORMS: tuple[str, ...] = (
    "товариство з обмеженою відповідальністю",
    "товариство з додатковою відповідальністю",
    "приватне акціонерне товариство",
    "публічне акціонерне товариство",
    "акціонерне товариство",
    "приватне підприємство",
    "державне підприємство",
    "комунальне підприємство",
    "дочірнє підприємство",
    "іноземне підприємство",
    "фермерське господарство",
    "громадська організація",
    "благодійна організація",
    "повне товариство",
    "командитне товариство",
    "тов",
    "тзов",
    "тдв",
    "прат",
    "пат",
    "ат",
    "пп",
    "дп",
    "кп",
    "го",
    "общество с ограниченной ответственностью",
    "закрытое акционерное общество",
    "открытое акционерное общество",
    "публичное акционерное общество",
    "акционерное общество",
    "ооо",
    "оао",
    "зао",
    "пао",
    "ао",
    "limited liability company",
    "limited liability partnership",
    "public limited company",
    "joint stock company",
    "private limited company",
    "limited",
    "ltd",
    "llc",
    "llp",
    "plc",
    "jsc",
    "pjsc",
    "cjsc",
    "ojsc",
    "ooo",
    "inc",
    "incorporated",
    "corp",
    "corporation",
    "gmbh",
    "ag",
    "sa",
    "srl",
    "bv",
    "co",
)
_QUOTES = re.compile(r"[«»\"“”„‘’']")
_PARENTHESES = re.compile(r"\([^)]*\)")


@cache
def _legal_form_tokens() -> tuple[tuple[str, ...], ...]:
    forms = {tuple(skeleton_tokens(form)) for form in LEGAL_FORMS}
    return tuple(sorted((form for form in forms if form), key=len, reverse=True))


def org_tokens(name: str) -> list[str]:
    """Folded words of an organisation name, without legal forms or bracketed notes."""
    text = _PARENTHESES.sub(" ", _QUOTES.sub(" ", name))
    tokens = skeleton_tokens(text)
    return _drop_legal_forms(tokens) or tokens


def org_words(name: str) -> list[str]:
    """The name's own words without the legal form, quotes or country note, as written:
    "Northgate Signals Ltd" gives ["Northgate", "Signals"]."""
    kept = set(org_tokens(name))
    text = _PARENTHESES.sub(" ", _QUOTES.sub(" ", name))
    return [word for word in text.split() if set(skeleton_tokens(word)) & kept]


def org_key(name: str) -> str:
    return " ".join(org_tokens(name))


def org_country(name: str) -> str | None:
    """A country named in the organisation's own text, as the Ukrainian register adds them."""
    return country_in(name)


def _drop_legal_forms(tokens: list[str]) -> list[str]:
    kept: list[str] = []
    index = 0
    while index < len(tokens):
        form = _form_at(tokens, index)
        if form:
            index += form
        else:
            kept.append(tokens[index])
            index += 1
    return kept


def _form_at(tokens: list[str], index: int) -> int:
    for form in _legal_form_tokens():
        if tuple(tokens[index : index + len(form)]) == form:
            return len(form)
    return 0


def looks_like_org(name: str) -> bool:
    """Whether a register's owner entry names an organisation rather than a person: quotes,
    a legal form or a country note give it away."""
    return (
        "«" in name
        or '"' in name
        or "(" in name
        or org_key(name) != " ".join(skeleton_tokens(_QUOTES.sub(" ", name)))
    )
