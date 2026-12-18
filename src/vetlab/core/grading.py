"""The Admiralty (NATO) system for grading information: source reliability A-F and the
credibility of the item itself 1-6, written together as "B2".

Reliability is a property of the source and comes from the policy file. Credibility is the
analyst's judgement of one piece of information; `suggest_credibility` only offers a
starting point from how well the record matched and how many independent sources agree.
"""

from dataclasses import dataclass
from enum import IntEnum, StrEnum

from vetlab.core.model import Band
from vetlab.errors import InvalidInputError


class Reliability(StrEnum):
    COMPLETELY_RELIABLE = "A"
    USUALLY_RELIABLE = "B"
    FAIRLY_RELIABLE = "C"
    NOT_USUALLY_RELIABLE = "D"
    UNRELIABLE = "E"
    CANNOT_BE_JUDGED = "F"


class Credibility(IntEnum):
    CONFIRMED = 1
    PROBABLY_TRUE = 2
    POSSIBLY_TRUE = 3
    DOUBTFUL = 4
    IMPROBABLE = 5
    CANNOT_BE_JUDGED = 6


@dataclass(frozen=True)
class Grade:
    reliability: Reliability
    credibility: Credibility

    def __str__(self) -> str:
        return f"{self.reliability.value}{self.credibility.value}"

    @classmethod
    def parse(cls, text: str) -> "Grade":
        """Read a grade such as "B2"."""
        if len(text) != 2:
            raise InvalidInputError(f"grade {text!r} is not a letter A-F and a digit 1-6")
        try:
            return cls(Reliability(text[0].upper()), Credibility(int(text[1])))
        except ValueError as error:
            raise InvalidInputError(
                f"grade {text!r} is not a letter A-F and a digit 1-6"
            ) from error


def suggest_credibility(band: Band, independent_sources: int) -> Credibility:
    """A starting credibility for information from a match; the analyst may change it."""
    if band is Band.STRONG:
        return Credibility.CONFIRMED if independent_sources >= 2 else Credibility.PROBABLY_TRUE
    if band is Band.POSSIBLE:
        return Credibility.PROBABLY_TRUE if independent_sources >= 2 else Credibility.POSSIBLY_TRUE
    if band is Band.WEAK:
        return Credibility.DOUBTFUL
    return Credibility.CANNOT_BE_JUDGED
