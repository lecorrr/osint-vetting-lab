"""Register identifiers: Ukrainian EDRPOU codes and UK company numbers."""

import re

_EDRPOU = re.compile(r"\d{8}")
_UK_COMPANY_NUMBER = re.compile(r"[A-Z0-9]{8}")


def edrpou_check_digit(code: str) -> int:
    """The check digit the State Statistics Service algorithm gives the first seven digits.

    Codes below 30000000 or above 60000000 weigh the digits 1-7, the others 7,1-6. A
    remainder of 10 is recomputed with every weight raised by 2; a second 10 gives 0.
    """
    if not _EDRPOU.fullmatch(code):
        raise ValueError(f"EDRPOU code {code!r} must be 8 digits")
    value = int(code)
    weights = (
        (1, 2, 3, 4, 5, 6, 7) if value < 30000000 or value > 60000000 else (7, 1, 2, 3, 4, 5, 6)
    )
    digits = [int(char) for char in code[:7]]
    remainder = sum(d * w for d, w in zip(digits, weights, strict=True)) % 11
    if remainder == 10:
        remainder = sum(d * (w + 2) for d, w in zip(digits, weights, strict=True)) % 11
        if remainder == 10:
            remainder = 0
    return remainder


def is_valid_edrpou(code: str) -> bool:
    return bool(_EDRPOU.fullmatch(code)) and edrpou_check_digit(code) == int(code[7])


def normalize_edrpou(raw: str) -> str | None:
    """Eight digits, padded with zeros as the register sometimes drops them, or None."""
    digits = re.sub(r"\D", "", raw)
    if not digits or len(digits) > 8:
        return None
    return digits.zfill(8)


def normalize_uk_company_number(raw: str) -> str | None:
    """Companies House numbers are eight characters; short numeric ones are zero-padded."""
    text = raw.strip().upper()
    if text.isdigit() and len(text) < 8:
        text = text.zfill(8)
    return text if _UK_COMPANY_NUMBER.fullmatch(text) else None
