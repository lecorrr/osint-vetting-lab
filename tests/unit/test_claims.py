from datetime import date

import pytest

from vetlab.core.claims import (
    Affiliation,
    Check,
    CheckCode,
    CheckOutcome,
    Claim,
    OrgFacts,
    OrgPerson,
    Severity,
    claim_identifier,
    hostile_state_links,
    undisclosed_affiliations,
    verify_claim,
)
from vetlab.core.model import ClaimRole, PersonName, PersonQuery

VERONIKA = PersonQuery(
    (PersonName("Савчин", "Вероніка", "Олександрівна"), PersonName("Savchyn", "Veronika")),
    date(1994, 1, 19),
    frozenset({"UA"}),
)


def claim(
    role: ClaimRole = ClaimRole.DIRECTOR,
    start: date = date(2019, 3, 1),
    end: date | None = date(2023, 6, 1),
    country: str = "GB",
    number: str | None = "ZZ482913",
    organisation: str = "Northgate Signals Ltd",
) -> Claim:
    return Claim("c1", organisation, country, number, role, start, end)


def facts(
    registered: date = date(2018, 1, 10),
    people: tuple[OrgPerson, ...] = (),
    dissolved: date | None = None,
) -> OrgFacts:
    return OrgFacts(
        register="gb_companies_house",
        found=True,
        name="NORTHGATE SIGNALS LTD",
        identifier="GB-COH:ZZ482913",
        registered_on=registered,
        dissolved_on=dissolved,
        people=people,
        recorded_roles=frozenset({ClaimRole.DIRECTOR}),
    )


def outcomes(checks: list[Check]) -> list[tuple[str, str]]:
    return [(check.outcome.value, check.code.value) for check in checks]


def test_a_claim_the_register_bears_out_is_confirmed() -> None:
    director = OrgPerson(
        "SAVCHYN, Veronika", ClaimRole.DIRECTOR, date(2019, 3, 4), date(2023, 5, 30)
    )
    checks = verify_claim(claim(), facts(people=(director,)), VERONIKA)
    assert outcomes(checks) == [
        ("confirmed", "organisation_registered"),
        ("confirmed", "role_on_register"),
    ]
    assert checks[1].values["name"] == "SAVCHYN, Veronika"


def test_starting_before_the_company_existed_is_a_high_discrepancy() -> None:
    checks = verify_claim(claim(), facts(registered=date(2021, 6, 2)), VERONIKA)
    started = checks[0]
    assert (started.outcome, started.code, started.severity) == (
        CheckOutcome.DISCREPANCY,
        CheckCode.STARTED_BEFORE_REGISTRATION,
        Severity.HIGH,
    )
    assert started.values == {"claimed_start": "2019-03-01", "registered_on": "2021-06-02"}
    assert started.claim_key == "c1"


def test_the_same_month_as_registration_is_not_a_discrepancy() -> None:
    checks = verify_claim(
        claim(start=date(2018, 1, 1)), facts(registered=date(2018, 1, 25)), VERONIKA
    )
    assert CheckCode.STARTED_BEFORE_REGISTRATION not in {check.code for check in checks}


def test_ending_after_dissolution_is_a_discrepancy() -> None:
    checks = verify_claim(claim(), facts(dissolved=date(2022, 1, 31)), VERONIKA)
    assert (CheckOutcome.DISCREPANCY, CheckCode.ENDED_AFTER_DISSOLUTION) in {
        (check.outcome, check.code) for check in checks
    }


def test_a_claimed_role_missing_from_a_register_that_records_it_is_a_discrepancy() -> None:
    someone_else = OrgPerson("HALE, Jonathan Peter", ClaimRole.DIRECTOR, date(2021, 6, 2))
    checks = verify_claim(claim(), facts(people=(someone_else,)), VERONIKA)
    missing = checks[-1]
    assert missing.code is CheckCode.ROLE_NOT_ON_REGISTER
    assert missing.values["listed"] == "1"


def test_an_employee_role_cannot_be_checked_in_an_officers_register() -> None:
    checks = verify_claim(claim(role=ClaimRole.EMPLOYEE), facts(), VERONIKA)
    assert outcomes(checks)[-1] == ("not_verifiable", "role_not_recorded_by_register")


def test_appointment_dates_far_from_the_claim_are_a_low_discrepancy() -> None:
    director = OrgPerson("Veronika SAVCHYN", ClaimRole.DIRECTOR, date(2020, 9, 1), None)
    checks = verify_claim(claim(), facts(people=(director,)), VERONIKA)
    period = checks[-1]
    assert (period.code, period.severity) == (CheckCode.ROLE_PERIOD_DIFFERS, Severity.LOW)
    assert period.values["appointed_on"] == "2020-09-01"


def test_an_unregistered_organisation_and_an_uncovered_country_are_told_apart() -> None:
    not_found = OrgFacts(register="ua_edr", found=False)
    assert outcomes(verify_claim(claim(country="UA"), not_found, VERONIKA)) == [
        ("discrepancy", "organisation_not_found")
    ]
    assert outcomes(verify_claim(claim(country="PL"), None, VERONIKA)) == [
        ("not_verifiable", "no_register_for_country")
    ]


@pytest.mark.parametrize(
    ("country", "number", "identifier"),
    [
        ("UA", "4127 391", "UA-EDR:04127391"),
        ("GB", "zz482913", "GB-COH:ZZ482913"),
        ("PL", "0000012345", None),
        ("UA", None, None),
        ("UA", "not a code", None),
    ],
)
def test_claim_numbers_become_register_identifiers(
    country: str, number: str | None, identifier: str | None
) -> None:
    assert claim_identifier(claim(country=country, number=number)) == identifier


BOREI = Affiliation(
    "m1", "ТОВ «БОРЕЙ ТЕХПОСТАЧ»", "UA-EDR:41273915", "UA", ClaimRole.BENEFICIAL_OWNER
)


def test_an_ownership_the_candidate_did_not_declare_is_reported() -> None:
    employment = claim(
        role=ClaimRole.EMPLOYEE, country="UA", number="41273915", organisation="Борей Техпостач"
    )
    checks = undisclosed_affiliations([employment], [BOREI])
    assert outcomes(checks) == [("discrepancy", "undisclosed_affiliation")]
    assert checks[0].match_key == "m1"
    assert checks[0].values["role"] == "beneficial_owner"


def test_a_declared_ownership_covers_the_affiliation_by_number_or_by_name() -> None:
    by_number = claim(
        role=ClaimRole.FOUNDER, country="UA", number="41273915", organisation="something else"
    )
    by_name = claim(
        role=ClaimRole.FOUNDER, country="UA", number=None, organisation="Борей Техпостач"
    )
    assert undisclosed_affiliations([by_number], [BOREI]) == []
    assert undisclosed_affiliations([by_name], [BOREI]) == []


def test_a_directorship_is_covered_by_any_declared_role_there() -> None:
    directorship = Affiliation(
        "m2", "Northgate Signals Ltd", "GB-COH:ZZ482913", "GB", ClaimRole.DIRECTOR
    )
    assert undisclosed_affiliations([claim(role=ClaimRole.EMPLOYEE)], [directorship]) == []


def test_co_owners_from_hostile_states_are_flagged() -> None:
    checks = hostile_state_links(
        BOREI,
        [("АТ «СЄВЄРНИЙ КОНТУР»", "RU"), ("ТОВ «ЛІСОВИЙ ДІМ»", "UA"), ("SOME LTD", None)],
        frozenset({"RU", "BY"}),
    )
    assert [check.values["co_owner"] for check in checks] == ["АТ «СЄВЄРНИЙ КОНТУР»"]
    assert checks[0].severity is Severity.HIGH
