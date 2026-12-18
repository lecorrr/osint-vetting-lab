"""Finding a person or an organisation in free text: news, forum posts, channel posts.

Ukrainian and Russian decline names: "Тарас Остапчук" appears as "Тараса Остапчука",
"Вероніка" as "Веронікою". A word counts as a form of a name when its folded spelling starts
with the name's stem and adds a short ending. A full name means the surname and the given
name (or an equivalent from the table in core.names) within two words of each other. A
surname alone is not a mention: it would raise every namesake in the country.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from rapidfuzz import fuzz

from vetlab.core.matching import POSSIBLE_PERSON, STRONG_PERSON, WEAK_PERSON
from vetlab.core.model import Band, MatchAssessment, PersonQuery, Reason, ReasonCode
from vetlab.core.names import GIVEN_NAME_GROUPS, given_name_group
from vetlab.core.orgs import org_tokens
from vetlab.core.translit import skeleton

NEARBY = 2  # words allowed between the surname and the given name
_ENDINGS = "аяоеєіїиуюйьaeiouy"
SNIPPET = 110  # characters of context on each side
_WORD = re.compile(r"[^\W\d_]+(?:['’ʼ-][^\W\d_]+)*")
_VOWELS = "aeiou"


@dataclass(frozen=True)
class _Word:
    folded: str
    start: int
    end: int


@dataclass(frozen=True)
class Mention:
    assessment: MatchAssessment
    snippet: str


@dataclass(frozen=True)
class Found:
    target: str  # "person" or "organisation"
    mention: Mention


def assess_text(
    text: str,
    query: PersonQuery,
    org_names: Sequence[str],
    found_by: tuple[str, str] | None = None,
) -> Found | None:
    """Whether an item mentions the person or one of their organisations.

    `found_by` is (phrase, target) when the source's own full-text search returned the
    item for that phrase: GDELT searches text this program never sees, so a result whose
    title does not show the name still counts, as a possible mention.
    """
    person = find_person(text, query, org_names)
    if person is not None:
        return Found("person", person)
    org = find_org(text, org_names)
    if org is not None:
        return Found("organisation", org)
    if found_by is None:
        return None
    phrase, target = found_by
    reason = Reason(ReasonCode.FOUND_BY_SOURCE_SEARCH, {"query": phrase})
    assessment = MatchAssessment(POSSIBLE_PERSON, Band.POSSIBLE, (reason,), phrase)
    return Found(target, Mention(assessment, snippet(text, 0, len(text)) or phrase))


def search_stem(surname: str) -> str:
    """The part of a surname every grammatical case keeps, for sources that search by
    prefix: "Ліщинська" and "Ліщинській" share "Ліщинськ", "Остапчук" keeps itself."""
    word = surname.strip()
    stem = word.rstrip(_ENDINGS + _ENDINGS.upper())
    return stem if len(stem) >= 4 else word


def words_of(text: str) -> list[_Word]:
    found = []
    for match in _WORD.finditer(text):
        folded = skeleton(match.group(0)).replace(" ", "")
        if folded:
            found.append(_Word(folded, match.start(), match.end()))
    return found


def is_form_of(word: str, name: str) -> bool:
    """Whether a folded word is the folded name or the name with a case ending."""
    if word == name:
        return True
    stem = name.rstrip(_VOWELS) if len(name) > 4 else name
    allowed = 4 if len(stem) >= 5 else 3
    if len(stem) >= 3 and word.startswith(stem) and len(word) - len(stem) <= allowed:
        return True
    return len(name) >= 6 and fuzz.ratio(word, name) >= 90


def find_person(text: str, query: PersonQuery, known_orgs: Sequence[str] = ()) -> Mention | None:
    """The strongest mention of the person in the text, or None."""
    words = words_of(text)
    surnames = {skeleton(name.surname).replace(" ", "") for name in query.names}
    givens = _given_forms(query)
    best: tuple[float, list[Reason], _Word, _Word] | None = None
    for index, word in enumerate(words):
        if not any(is_form_of(word.folded, surname) for surname in surnames):
            continue
        for at in range(max(0, index - NEARBY - 1), min(len(words), index + NEARBY + 2)):
            if at == index:
                continue
            other = words[at]
            candidate = _with_given(other, givens, adjacent=abs(at - index) == 1)
            if candidate and (best is None or candidate[0] > best[0]):
                first, last = sorted((word, other), key=lambda w: w.start)
                best = (candidate[0], candidate[1], first, last)
    if best is None:
        return None
    score, reasons, first, last = best
    org = _first_org(text, known_orgs)
    if org is not None and score >= POSSIBLE_PERSON:
        score = max(score, STRONG_PERSON)
        reasons.append(Reason(ReasonCode.KNOWN_ORG_IN_TEXT, {"record": org}))
    band = _band(score, org is not None)
    phrase = text[first.start : last.end]
    assessment = MatchAssessment(round(score, 3), band, tuple(reasons), phrase)
    return Mention(assessment, snippet(text, first.start, last.end))


def _given_forms(query: PersonQuery) -> set[str]:
    forms = set()
    for name in query.names:
        folded = skeleton(name.given).replace(" ", "")
        forms.add(folded)
        group = given_name_group(folded)
        if group is not None:
            forms.update(skeleton(member).replace(" ", "") for member in GIVEN_NAME_GROUPS[group])
    return forms


def _with_given(
    other: _Word, givens: set[str], *, adjacent: bool
) -> tuple[float, list[Reason]] | None:
    if len(other.folded) > 1 and any(is_form_of(other.folded, given) for given in givens):
        return 0.9, [Reason(ReasonCode.NAME_IN_TEXT)]
    if adjacent and len(other.folded) == 1 and any(g.startswith(other.folded) for g in givens):
        return WEAK_PERSON, [Reason(ReasonCode.SURNAME_AND_INITIAL_IN_TEXT)]
    return None


def _band(score: float, corroborated: bool) -> Band:
    if corroborated and score >= STRONG_PERSON:
        return Band.STRONG
    if score >= POSSIBLE_PERSON:
        return Band.POSSIBLE
    if score >= WEAK_PERSON:
        return Band.WEAK
    return Band.NONE


def find_org(text: str, names: Sequence[str]) -> Mention | None:
    """An organisation named in the text, its legal form and quotes aside."""
    words = words_of(text)
    for name in names:
        tokens = org_tokens(name)
        if not tokens:
            continue
        for index in range(len(words) - len(tokens) + 1):
            window = words[index : index + len(tokens)]
            if all(is_form_of(w.folded, t) for w, t in zip(window, tokens, strict=True)):
                start, end = window[0].start, window[-1].end
                reason = Reason(ReasonCode.ORG_NAME_IN_TEXT, {"record": text[start:end]})
                assessment = MatchAssessment(0.9, Band.POSSIBLE, (reason,), text[start:end])
                return Mention(assessment, snippet(text, start, end))
    return None


def _first_org(text: str, names: Sequence[str]) -> str | None:
    mention = find_org(text, names)
    return mention.assessment.matched_name if mention else None


def snippet(text: str, start: int, end: int) -> str:
    """The matched words with some context, whitespace collapsed, on word boundaries."""
    left = max(0, start - SNIPPET)
    right = min(len(text), end + SNIPPET)
    while left > 0 and not text[left - 1].isspace():
        left -= 1
    while right < len(text) and not text[right].isspace():
        right += 1
    shown = " ".join(text[left:right].split())
    return ("... " if left > 0 else "") + shown + (" ..." if right < len(text) else "")
