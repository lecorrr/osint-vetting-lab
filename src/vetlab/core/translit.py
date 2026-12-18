"""Romanisation and folding of Ukrainian, Russian and Latin spellings of names.

`romanize_uk` follows the official Ukrainian system (Cabinet of Ministers resolution No. 55
of 27 January 2010), which Ukrainian passports use. `skeleton` folds any spelling, Cyrillic
or Latin, to a key in which the usual differences between the Ukrainian, Russian and
English spellings of one name disappear ("Ліщинська", "Лищинская" and "Lishchinskaya" all
give "lisinska"). Skeletons are for finding and comparing names, never for display.
"""

import re
import unicodedata

# Letters romanised differently at the start of a word.
_UK_WORD_INITIAL = {"є": "ye", "ї": "yi", "й": "y", "ю": "yu", "я": "ya"}
_UK_LETTERS = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "h",
    "ґ": "g",
    "д": "d",
    "е": "e",
    "є": "ie",
    "ж": "zh",
    "з": "z",
    "и": "y",
    "і": "i",
    "ї": "i",
    "й": "i",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "kh",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "shch",
    "ь": "",
    "ю": "iu",
    "я": "ia",
    # Russian letters that Ukrainian lacks, romanised as in Russian passports.
    "ё": "e",
    "ъ": "ie",
    "ы": "y",
    "э": "e",
}
_APOSTROPHES = frozenset("'’ʼ`")
_CYRILLIC = re.compile(r"[\u0400-\u04ff]")
_WORD = re.compile(r"[^\W\d_]+(?:['’ʼ`][^\W\d_]+)*")

# Spelling differences folded away, longest first. Upper-case results mark letters that
# the later steps must leave alone.
_DIGRAPHS = (
    ("shch", "S"),
    ("tsch", "C"),
    ("sch", "S"),
    ("tch", "C"),
    ("sh", "S"),
    ("ch", "C"),
    ("zh", "Z"),
    ("kh", "H"),
    ("ts", "C"),
    ("tz", "C"),
    ("cz", "C"),
    ("ph", "F"),
)
# A Latin "c" sounds like "k" before a, o, u, a consonant or the end of a word.
_HARD_C = re.compile(r"c(?=[aoubdfgjklmnpqrstvwxz]|$)")
_REPEATS = re.compile(r"(.)\1+")


def has_cyrillic(text: str) -> bool:
    return _CYRILLIC.search(text) is not None


def romanize_uk(text: str) -> str:
    """Romanise Ukrainian (and Russian) letters; anything else passes through unchanged."""
    return _WORD.sub(_romanize_word, text)


def _romanize_word(match: re.Match[str]) -> str:
    word = match.group(0)
    lower = word.lower()
    parts: list[str] = []
    index = 0
    while index < len(lower):
        char = lower[index]
        if char in _APOSTROPHES:
            index += 1
            continue
        if char == "з" and lower[index + 1 : index + 2] == "г":
            # "зг" is "zgh", so that it is not read as "ж" (zh).
            parts.append("zgh")
            index += 2
            continue
        if index == 0 and char in _UK_WORD_INITIAL:
            parts.append(_UK_WORD_INITIAL[char])
        else:
            parts.append(_UK_LETTERS.get(char, char))
        index += 1
    roman = "".join(parts)
    if len(word) > 1 and word.isupper():
        return roman.upper()
    if word[:1].isupper():
        return roman[:1].upper() + roman[1:]
    return roman


def skeleton_tokens(text: str) -> list[str]:
    """The folded key of each word in `text`. Hyphenated words stay one token."""
    latin = romanize_uk(text)
    plain = unicodedata.normalize("NFKD", latin)
    plain = "".join(char for char in plain if not unicodedata.combining(char)).lower()
    plain = re.sub(r"[-‐–]", "", plain)
    words = re.sub(r"[^a-z]+", " ", plain).split()
    return [folded for folded in (_fold_word(word) for word in words) if folded]


def skeleton(text: str) -> str:
    return " ".join(skeleton_tokens(text))


def _fold_word(word: str) -> str:
    word = word.replace("ck", "k")
    for spelling, folded in _DIGRAPHS:
        word = word.replace(spelling, folded)
    word = _HARD_C.sub("k", word)
    word = word.replace("c", "C").replace("x", "ks").replace("w", "v").replace("q", "k")
    word = word.replace("y", "i").replace("j", "i").replace("g", "h")
    word = _REPEATS.sub(r"\1", word.lower())
    # Ukrainian "є" (ie) where Russian has "е" (e): "Сєвєрний" and "Северный".
    word = word.replace("ie", "e")
    if word.endswith("aia") and len(word) > 4:
        # Russian feminine "-ая" against Ukrainian "-а".
        word = word[:-2]
    return word
