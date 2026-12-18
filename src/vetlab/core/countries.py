"""Country names as registers write them, mapped to ISO 3166-1 alpha-2 codes."""

import re

_NAMES: dict[str, tuple[str, ...]] = {
    "UA": ("україна", "украина", "ukraine"),
    "RU": (
        "російська федерація",
        "росія",
        "российская федерация",
        "россия",
        "russian federation",
        "russia",
    ),
    "BY": ("республіка білорусь", "білорусь", "беларусь", "республика беларусь", "belarus"),
    "IR": ("іран", "ісламська республіка іран", "iran"),
    "KP": ("корейська народно-демократична республіка", "кндр", "north korea"),
    "PL": ("польща", "poland"),
    "CY": ("кіпр", "республіка кіпр", "cyprus"),
    "GB": ("велика британія", "сполучене королівство", "united kingdom", "great britain"),
    "US": ("сша", "сполучені штати америки", "united states", "usa"),
    "DE": ("німеччина", "germany"),
    "MD": ("молдова", "республіка молдова", "moldova"),
    "GE": ("грузія", "georgia"),
    "KZ": ("казахстан", "kazakhstan"),
    "LT": ("литва", "lithuania"),
    "LV": ("латвія", "latvia"),
    "EE": ("естонія", "estonia"),
    "CZ": ("чехія", "чеська республіка", "czechia", "czech republic"),
    "TR": ("туреччина", "turkey", "türkiye"),
    "AE": ("об'єднані арабські емірати", "оае", "united arab emirates", "uae"),
    "CN": ("китай", "китайська народна республіка", "china"),
    "IL": ("ізраїль", "israel"),
    "NL": ("нідерланди", "netherlands"),
    "CH": ("швейцарія", "switzerland"),
    "VG": ("британські віргінські острови", "british virgin islands"),
    "SC": ("сейшели", "сейшельські острови", "seychelles"),
    "BZ": ("беліз", "belize"),
}
_BY_NAME = {name: code for code, names in _NAMES.items() for name in names}
_APOSTROPHES = re.compile(r"[’ʼ`]")


def country_code(name: str) -> str | None:
    """The ISO code of a country name or code as a register writes it, or None."""
    text = _APOSTROPHES.sub("'", name).strip().casefold()
    if re.fullmatch(r"[a-z]{2}", text):
        return text.upper()
    return _BY_NAME.get(text)


def country_in(text: str) -> str | None:
    """The first country named anywhere in `text`, for "НАЗВА (РОСІЙСЬКА ФЕДЕРАЦІЯ)"."""
    folded = _APOSTROPHES.sub("'", text).casefold()
    found = [
        (position, code)
        for name, code in _BY_NAME.items()
        if (position := _find_word(folded, name)) >= 0
    ]
    return min(found)[1] if found else None


def _find_word(text: str, phrase: str) -> int:
    match = re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text)
    return match.start() if match else -1
