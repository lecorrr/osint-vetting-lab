"""Scoring a source record against the person or organisation being vetted.

The matcher proposes and an analyst decides. Every score carries the reasons behind it, so
the analyst, and later the report's reader, can see why a record was raised and why it was
confirmed or rejected. A name alone never makes a strong match: that takes an independent
identifier such as a birth date or a register code.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import permutations

from rapidfuzz import fuzz

from vetlab.core.model import (
    Band,
    MatchAssessment,
    OrgRecord,
    PersonName,
    PersonQuery,
    PersonRecord,
    Reason,
    ReasonCode,
)
from vetlab.core.names import father_group, father_stem, given_name_group, is_patronymic
from vetlab.core.orgs import org_key
from vetlab.core.translit import skeleton

STRONG_PERSON = 0.9
POSSIBLE_PERSON = 0.8
WEAK_PERSON = 0.65
STRONG_ORG = 0.97
POSSIBLE_ORG = 0.88
WEAK_ORG = 0.8

_BIRTH_ADJUSTMENT = {
    ReasonCode.BIRTH_DATE_SAME: 0.1,
    ReasonCode.BIRTH_MONTH_SAME: 0.08,
    ReasonCode.BIRTH_YEAR_SAME: 0.03,
    ReasonCode.BIRTH_DATE_CONFLICT: -0.3,
    ReasonCode.BIRTH_DATE_UNKNOWN: 0.0,
}
_IDENTIFYING_BIRTH = frozenset({ReasonCode.BIRTH_DATE_SAME, ReasonCode.BIRTH_MONTH_SAME})
_PARTIAL_DATE = re.compile(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?")


@dataclass(frozen=True)
class _Word:
    folded: str
    written: str  # as the record writes it, for the reasons a person reads


def _words(name: str) -> list[_Word]:
    return [
        _Word(folded, word.strip(",.;:()"))
        for word in name.split()
        for folded in skeleton(word).split()
    ]


@dataclass(frozen=True)
class _Parts:
    surname: str
    given: str
    given_group: int | None
    patronymic: str | None


def match_person(query: PersonQuery, record: PersonRecord) -> MatchAssessment:
    best: tuple[float, tuple[Reason, ...], str] | None = None
    # The patronymic belongs to the person, not to one spelling: passport spellings omit it.
    patronymic = next((name.patronymic for name in query.names if name.patronymic), None)
    readings = [_parts(name, patronymic) for name in query.names]
    for record_name in record.names:
        words = _words(record_name)
        if not words:
            continue
        for parts in readings:
            score, reasons = _name_score(parts, words)
            if best is None or score > best[0]:
                best = (score, reasons, record_name)
    if best is None:
        return MatchAssessment(0.0, Band.NONE, (), "")
    name_score, reasons, matched_name = best
    birth = compare_birth(query.birth_date, record.birth_dates)
    score = name_score + _BIRTH_ADJUSTMENT[birth.code]
    extra: tuple[Reason, ...] = (birth,)
    country = _compare_countries(query.citizenships, record.countries)
    if country is not None:
        score += 0.03 if country.code is ReasonCode.COUNTRY_AGREES else -0.05
        extra += (country,)
    score = round(min(max(score, 0.0), 1.0), 3)
    return MatchAssessment(score, _person_band(score, birth.code), reasons + extra, matched_name)


def _parts(name: PersonName, patronymic: str | None) -> _Parts:
    given = skeleton(name.given)
    folded_patronymic = skeleton(patronymic) if patronymic else None
    return _Parts(skeleton(name.surname), given, given_name_group(given), folded_patronymic)


def _person_band(score: float, birth: ReasonCode) -> Band:
    if score >= STRONG_PERSON and birth in _IDENTIFYING_BIRTH:
        return Band.STRONG
    if score >= POSSIBLE_PERSON:
        return Band.POSSIBLE
    if score >= WEAK_PERSON:
        return Band.WEAK
    return Band.NONE


def _name_score(parts: _Parts, words: Sequence[_Word]) -> tuple[float, tuple[Reason, ...]]:
    """The best way of reading the record's words as surname, given name and patronymic."""
    best: tuple[float, tuple[Reason, ...]] = (0.0, ())
    if len(words) == 1:
        surname = fuzz.ratio(parts.surname, words[0].folded) / 100
        return surname * 0.5, (_surname_reason(surname, words[0]),)
    patronymic_slots = [i for i, word in enumerate(words) if is_patronymic(word.folded)]
    for surname_at, given_at in permutations(range(len(words)), 2):
        free = [words[i] for i in patronymic_slots if i not in (surname_at, given_at)]
        candidate = _score_reading(parts, words[surname_at], words[given_at], free)
        if candidate[0] > best[0]:
            best = candidate
    return best


def _score_reading(
    parts: _Parts, surname_word: _Word, given_word: _Word, free: list[_Word]
) -> tuple[float, tuple[Reason, ...]]:
    surname = fuzz.ratio(parts.surname, surname_word.folded) / 100
    given, given_code = _given_similarity(parts, given_word.folded)
    reasons = [
        _surname_reason(surname, surname_word),
        Reason(given_code, {"record": given_word.written}),
    ]
    if parts.patronymic and free:
        patronymic, word = max(
            ((_patronymic_similarity(parts.patronymic, w.folded), w) for w in free),
            key=lambda pair: pair[0],
        )
        score = 0.5 * surname + 0.35 * given + 0.15 * patronymic
        if patronymic >= 0.8:
            reasons.append(Reason(ReasonCode.PATRONYMIC_SAME, {"record": word.written}))
        else:
            score -= 0.15
            reasons.append(Reason(ReasonCode.PATRONYMIC_DIFFERS, {"record": word.written}))
    else:
        score = (0.5 * surname + 0.35 * given) / 0.85
        if parts.patronymic:
            reasons.append(Reason(ReasonCode.PATRONYMIC_NOT_ON_RECORD))
    # A different surname or given name is not made up for by the other parts agreeing.
    if surname < 0.8:
        score *= surname
    if given < 0.7:
        score *= given
    return score, tuple(reasons)


def _surname_reason(similarity: float, word: _Word) -> Reason:
    if similarity >= 0.95:
        code = ReasonCode.SURNAME_SAME
    elif similarity >= 0.8:
        code = ReasonCode.SURNAME_SIMILAR
    else:
        code = ReasonCode.SURNAME_DIFFERS
    return Reason(code, {"record": word.written, "similarity": round(similarity, 2)})


def _given_similarity(parts: _Parts, token: str) -> tuple[float, ReasonCode]:
    if token == parts.given:
        return 1.0, ReasonCode.GIVEN_NAME_SAME
    if len(token) == 1:
        if parts.given.startswith(token):
            return 0.7, ReasonCode.GIVEN_NAME_INITIAL
        return 0.0, ReasonCode.GIVEN_NAME_DIFFERS
    if parts.given_group is not None and given_name_group(token) == parts.given_group:
        return 1.0, ReasonCode.GIVEN_NAME_EQUIVALENT
    similarity = fuzz.ratio(parts.given, token) / 100
    if similarity >= 0.8:
        return similarity, ReasonCode.GIVEN_NAME_SIMILAR
    return similarity, ReasonCode.GIVEN_NAME_DIFFERS


def _patronymic_similarity(query: str, token: str) -> float:
    group = father_group(query)
    if group is not None and father_group(token) == group:
        return 1.0
    return fuzz.ratio(father_stem(query), father_stem(token)) / 100


def compare_birth(subject: date | None, record_dates: Iterable[str]) -> Reason:
    """Compare a full birth date with a record's dates, which may give only a year or month."""
    parsed = [match.groups() for text in record_dates if (match := _PARTIAL_DATE.fullmatch(text))]
    if subject is None or not parsed:
        return Reason(ReasonCode.BIRTH_DATE_UNKNOWN)
    agreements: list[ReasonCode] = []
    for year, month, day in parsed:
        if int(year) != subject.year:
            continue
        if month is None:
            agreements.append(ReasonCode.BIRTH_YEAR_SAME)
        elif int(month) == subject.month:
            if day is None:
                agreements.append(ReasonCode.BIRTH_MONTH_SAME)
            elif int(day) == subject.day:
                agreements.append(ReasonCode.BIRTH_DATE_SAME)
    record_text = ", ".join(sorted({"-".join(p for p in parts if p) for parts in parsed}))
    if not agreements:
        return Reason(ReasonCode.BIRTH_DATE_CONFLICT, {"record": record_text})
    order = [ReasonCode.BIRTH_DATE_SAME, ReasonCode.BIRTH_MONTH_SAME, ReasonCode.BIRTH_YEAR_SAME]
    return Reason(min(agreements, key=order.index), {"record": record_text})


def _compare_countries(subject: frozenset[str], record: frozenset[str]) -> Reason | None:
    if not subject or not record:
        return None
    shown = {"record": ", ".join(sorted(record))}
    if subject & record:
        return Reason(ReasonCode.COUNTRY_AGREES, shown)
    return Reason(ReasonCode.COUNTRY_DIFFERS, shown)


def match_org(query: OrgRecord, record: OrgRecord) -> MatchAssessment:
    """Compare two organisations. Identifiers are "SCHEME:value", such as "UA-EDR:12345678"."""
    names = [
        (fuzz.token_sort_ratio(org_key(q), org_key(r)) / 100, r)
        for q in query.names
        for r in record.names
        if org_key(q) and org_key(r)
    ]
    if not names:
        return MatchAssessment(0.0, Band.NONE, (), "")
    similarity, matched_name = max(names)
    reasons = [_org_name_reason(similarity)]
    score = similarity
    shared = query.identifiers & record.identifiers
    if shared:
        reasons.append(Reason(ReasonCode.IDENTIFIER_SAME, {"identifier": sorted(shared)[0]}))
        score = 1.0
    elif _schemes(query.identifiers) & _schemes(record.identifiers):
        reasons.append(Reason(ReasonCode.IDENTIFIER_DIFFERS))
        score *= 0.5
    country = _compare_countries(query.countries, record.countries)
    if country is not None:
        reasons.append(country)
        if country.code is ReasonCode.COUNTRY_DIFFERS:
            score -= 0.05
    score = round(min(max(score, 0.0), 1.0), 3)
    return MatchAssessment(score, _org_band(score, shared, country), tuple(reasons), matched_name)


def _org_name_reason(similarity: float) -> Reason:
    if similarity >= 0.97:
        return Reason(ReasonCode.ORG_NAME_SAME, {"similarity": round(similarity, 2)})
    if similarity >= WEAK_ORG:
        return Reason(ReasonCode.ORG_NAME_SIMILAR, {"similarity": round(similarity, 2)})
    return Reason(ReasonCode.ORG_NAME_DIFFERS, {"similarity": round(similarity, 2)})


def _schemes(identifiers: frozenset[str]) -> set[str]:
    return {identifier.split(":", 1)[0] for identifier in identifiers if ":" in identifier}


def _org_band(score: float, shared: frozenset[str], country: Reason | None) -> Band:
    agrees = country is not None and country.code is ReasonCode.COUNTRY_AGREES
    if shared or (score >= STRONG_ORG and agrees):
        return Band.STRONG
    if score >= POSSIBLE_ORG:
        return Band.POSSIBLE
    if score >= WEAK_ORG:
        return Band.WEAK
    return Band.NONE


_CASE_SPLIT = re.compile(r"\s+(?:v|vs)\.?\s+", re.IGNORECASE)
_CASE_PREFIX = re.compile(r"^(?:in\s+re|matter\s+of|in\s+the\s+matter\s+of)\s+", re.IGNORECASE)


def case_parties(case_name: str) -> list[str]:
    """The parties of a case name such as "Brightline Ledger Inc. v. Savchyn"."""
    name = _CASE_PREFIX.sub("", case_name.strip())
    return [party.strip(" ,.") for party in _CASE_SPLIT.split(name) if party.strip(" ,.")]


def match_case(
    query: PersonQuery, case_name: str, known_orgs: Sequence[OrgRecord]
) -> MatchAssessment:
    """Whether a court case may involve the person. Case names carry no birth dates and often
    only a surname, so the best this gives is a possible match; it becomes one when another
    party is an organisation from the candidate's own history."""
    best = MatchAssessment(0.0, Band.NONE, (), "")
    parties = case_parties(case_name)
    for index, party in enumerate(parties):
        candidate = _party_score(query, party)
        if candidate.score <= best.score:
            continue
        others = parties[:index] + parties[index + 1 :]
        best = _with_known_orgs(candidate, others, known_orgs)
    return best


def _party_score(query: PersonQuery, party: str) -> MatchAssessment:
    tokens = skeleton(party).split()
    if len(tokens) == 1:
        surnames = [skeleton(name.surname) for name in query.names]
        similarity = max(fuzz.ratio(surname, tokens[0]) / 100 for surname in surnames)
        if similarity < 0.95:
            return MatchAssessment(0.0, Band.NONE, (), party)
        reason = Reason(ReasonCode.SURNAME_ONLY_IN_CASE, {"record": party})
        return MatchAssessment(WEAK_PERSON, Band.WEAK, (reason,), party)
    assessment = match_person(PersonQuery(query.names, None, frozenset()), PersonRecord((party,)))
    reasons = tuple(r for r in assessment.reasons if r.code is not ReasonCode.BIRTH_DATE_UNKNOWN)
    return MatchAssessment(assessment.score, _case_band(assessment.score), reasons, party)


def _with_known_orgs(
    candidate: MatchAssessment, others: Sequence[str], known_orgs: Sequence[OrgRecord]
) -> MatchAssessment:
    for party in others:
        for org in known_orgs:
            if match_org(OrgRecord((party,)), org).band in (Band.STRONG, Band.POSSIBLE):
                score = round(min(candidate.score + 0.2, 1.0), 3)
                reason = Reason(ReasonCode.KNOWN_ORG_IS_PARTY, {"record": party})
                return MatchAssessment(
                    score, _case_band(score), (*candidate.reasons, reason), candidate.matched_name
                )
    return candidate


def _case_band(score: float) -> Band:
    if score >= POSSIBLE_PERSON:
        return Band.POSSIBLE
    if score >= WEAK_PERSON:
        return Band.WEAK
    return Band.NONE
