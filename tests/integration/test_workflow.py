"""The three fictional candidates through screening, review, findings and approval."""

import uuid
from collections import Counter
from collections.abc import Callable
from datetime import datetime

import pytest
from sqlalchemy import select

from tests.integration.helpers import open_case
from vetlab.db.tables import Check, Finding, Match, Screening
from vetlab.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from vetlab.services import cases, review, screening
from vetlab.services.screening import ScreeningTools
from vetlab.services.users import Actor
from vetlab.synthetic.world import BOREI, World
from vetlab.wiring import Wiring

pytestmark = pytest.mark.usefixtures("imported")


def screen(
    wiring: Wiring,
    tools: ScreeningTools,
    actor: Actor,
    case_id: uuid.UUID,
    clock: Callable[[], datetime],
) -> uuid.UUID:
    with wiring.sessions.begin() as session:
        return screening.run_screening(session, actor, case_id, tools, clock)


def matches_of(wiring: Wiring, actor: Actor, case_id: uuid.UUID) -> list[Match]:
    with wiring.sessions() as session:
        return review.latest_matches(session, actor, case_id)


def checks_of(wiring: Wiring, actor: Actor, case_id: uuid.UUID) -> list[Check]:
    with wiring.sessions() as session:
        return review.latest_checks(session, actor, case_id)


def decide(
    wiring: Wiring,
    actor: Actor,
    case_id: uuid.UUID,
    match: Match,
    confirm: bool,
    clock: Callable[[], datetime],
) -> None:
    with wiring.sessions.begin() as session:
        review.decide_match(
            session,
            actor,
            case_id,
            match.id,
            confirm=confirm,
            reason="Reviewed against the record and the candidate's file.",
            now=clock(),
        )


def test_the_clean_candidate_has_only_a_ruled_out_namesake(
    wiring: Wiring,
    tools: ScreeningTools,
    world: World,
    analyst: Actor,
    clock: Callable[[], datetime],
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    screen(wiring, tools, analyst, case_id, clock)
    found = matches_of(wiring, analyst, case_id)
    sanctions = [m for m in found if m.source == "opensanctions" and m.parent_id is None]
    assert [(m.record["name"], m.band) for m in sanctions] == [("Oksana LISHCHINSKAYA", "weak")]
    partner = [m for m in found if m.parent_id is not None]
    assert [(m.record["name"], m.target, m.band) for m in partner] == [
        ("Dmitriy Petrovich KRAVETS", "person", "possible")
    ]
    assert partner[0].link[1] == {
        "relation": "co_owner",
        "name": "КРАВЕЦЬ ДМИТРО ПЕТРОВИЧ",
        "role": "founder",
    }
    reasons = {reason["code"] for reason in sanctions[0].reasons}
    assert {"birth_date_conflict", "country_differs"} <= reasons
    roles = sorted(m.record["role"] for m in found if m.source == "ua_edr")
    assert roles == ["beneficiary", "founder", "signer"]
    outcomes = Counter((c.outcome, c.code) for c in checks_of(wiring, analyst, case_id))
    assert outcomes[("confirmed", "role_on_register")] == 1
    assert outcomes[("not_verifiable", "role_not_recorded_by_register")] == 1
    assert not [code for outcome, code in outcomes if outcome == "discrepancy"]


def test_an_undisclosed_stake_next_to_a_sanctioned_co_founder_is_found(
    wiring: Wiring,
    tools: ScreeningTools,
    world: World,
    analyst: Actor,
    clock: Callable[[], datetime],
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("ostapchuk"))
    screen(wiring, tools, analyst, case_id, clock)
    found = matches_of(wiring, analyst, case_id)
    own = [m for m in found if m.parent_id is None]
    assert {m.record["company"]["edrpou"] for m in own} == {BOREI}
    linked = [m for m in found if m.parent_id is not None]
    assert [(m.record["name"], m.band, m.target) for m in linked] == [
        ("Severny Kontur JSC", "strong", "organisation")
    ]
    assert linked[0].link[1]["relation"] == "co_owner"
    codes = {c.code for c in checks_of(wiring, analyst, case_id) if c.outcome == "discrepancy"}
    assert codes == {"undisclosed_affiliation", "hostile_state_link"}

    for match in own + linked:  # parents come first
        decide(wiring, analyst, case_id, match, True, clock)
    with wiring.sessions.begin() as session:
        assert (
            review.draft_findings(session, analyst, case_id, wiring.settings.policy, clock()) == 3
        )
        assert (
            review.draft_findings(session, analyst, case_id, wiring.settings.policy, clock()) == 0
        )  # nothing is drafted twice
        findings = review.list_findings(session, analyst, case_id)
    assert sorted(f.category for f in findings) == [
        "hostile_state",
        "sanctions",
        "undisclosed_interest",
    ]
    sanctions = next(f for f in findings if f.category == "sanctions")
    assert f"{sanctions.reliability}{sanctions.credibility}" == "B2"
    assert "Severny Kontur JSC" in sanctions.statement_en
    undisclosed = next(f for f in findings if f.category == "undisclosed_interest")
    assert "declared having no business interests" in undisclosed.statement_en


def test_an_invented_history_and_a_lawsuit_are_found(
    wiring: Wiring,
    tools: ScreeningTools,
    world: World,
    analyst: Actor,
    clock: Callable[[], datetime],
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    screen(wiring, tools, analyst, case_id, clock)
    cases_found = {m.record["case_name"]: m.band for m in matches_of(wiring, analyst, case_id)}
    assert cases_found == {
        "Brightline Ledger Inc. v. Savchyn": "possible",
        "Savchyn v. Ortega": "weak",
    }
    codes = {c.code for c in checks_of(wiring, analyst, case_id)}
    assert {
        "started_before_registration",
        "role_not_on_register",
        "no_register_for_country",
    } <= codes
    with wiring.sessions() as session:
        evidence_for_uk = [
            c
            for c in review.latest_checks(session, analyst, case_id)
            if c.code == "started_before_registration"
        ]
    assert len(evidence_for_uk) == 2  # Northgate and Data Vector
    assert all(check.evidence_id for check in evidence_for_uk)


def test_screening_needs_consent_and_skips_sources_outside_it(
    wiring: Wiring,
    tools: ScreeningTools,
    world: World,
    analyst: Actor,
    clock: Callable[[], datetime],
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("savchyn"), scopes=("court_records",))
    screening_id = screen(wiring, tools, analyst, case_id, clock)
    with wiring.sessions() as session:
        outcome = session.get_one(Screening, screening_id).sources
    assert outcome["us_courtlistener"]["status"] == "ok"
    assert outcome["opensanctions"] == {"status": "skipped", "reason": "outside_consent"}
    assert outcome["ua_edr"]["status"] == "skipped"
    codes = {c.code for c in checks_of(wiring, analyst, case_id)}
    assert "register_not_consulted" in codes
    with wiring.sessions.begin() as session:
        cases.withdraw_consent(session, analyst, case_id, clock())
    with wiring.sessions.begin() as session, pytest.raises(ConflictError, match="no consent"):
        screening.run_screening(session, analyst, case_id, tools, clock)


def test_a_failing_source_is_recorded_and_the_rest_carry_on(
    wiring: Wiring,
    world: World,
    analyst: Actor,
    clock: Callable[[], datetime],
) -> None:
    broken = ScreeningTools(wiring.blobs, wiring.settings.policy, None, None)
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    screening_id = screen(wiring, broken, analyst, case_id, clock)
    with wiring.sessions() as session:
        outcome = session.get_one(Screening, screening_id).sources
    assert outcome["gb_companies_house"] == {"status": "skipped", "reason": "not_configured"}
    assert outcome["ua_edr"]["status"] == "ok"


def test_decisions_need_reasons_and_carry_over_to_a_new_screening(
    wiring: Wiring,
    tools: ScreeningTools,
    world: World,
    analyst: Actor,
    clock: Callable[[], datetime],
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    screen(wiring, tools, analyst, case_id, clock)
    namesake = next(m for m in matches_of(wiring, analyst, case_id) if m.source == "opensanctions")
    with wiring.sessions.begin() as session, pytest.raises(InvalidInputError, match="reason"):
        review.decide_match(
            session, analyst, case_id, namesake.id, confirm=False, reason="no", now=clock()
        )
    decide(wiring, analyst, case_id, namesake, False, clock)
    screen(wiring, tools, analyst, case_id, clock)
    again = next(m for m in matches_of(wiring, analyst, case_id) if m.source == "opensanctions")
    assert again.id != namesake.id
    assert (again.status, again.decision_note) == (
        "rejected",
        "Reviewed against the record and the candidate's file.",
    )


def test_a_linked_match_waits_for_its_parent(
    wiring: Wiring,
    tools: ScreeningTools,
    world: World,
    analyst: Actor,
    clock: Callable[[], datetime],
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("ostapchuk"))
    screen(wiring, tools, analyst, case_id, clock)
    child = next(m for m in matches_of(wiring, analyst, case_id) if m.parent_id)
    with wiring.sessions.begin() as session, pytest.raises(ConflictError, match="first"):
        review.decide_match(
            session,
            analyst,
            case_id,
            child.id,
            confirm=True,
            reason="Looks like the same company.",
            now=clock(),
        )


def test_approval_is_a_supervisors_act_on_a_reviewed_case(
    wiring: Wiring,
    tools: ScreeningTools,
    world: World,
    analyst: Actor,
    supervisor: Actor,
    clock: Callable[[], datetime],
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"))
    with (
        wiring.sessions.begin() as session,
        pytest.raises(ConflictError, match="not been screened"),
    ):
        cases.approve_case(session, supervisor, case_id, clock())
    screen(wiring, tools, analyst, case_id, clock)
    with wiring.sessions.begin() as session, pytest.raises(ForbiddenError, match="supervisor"):
        cases.approve_case(session, analyst, case_id, clock())
    with wiring.sessions.begin() as session, pytest.raises(ConflictError, match="wait"):
        cases.approve_case(session, supervisor, case_id, clock())
    for match in matches_of(wiring, analyst, case_id):
        decide(wiring, analyst, case_id, match, match.source == "ua_edr", clock)
    with wiring.sessions.begin() as session:
        cases.approve_case(session, supervisor, case_id, clock())
    with wiring.sessions.begin() as session, pytest.raises(ConflictError, match="approved"):
        review.draft_findings(session, analyst, case_id, wiring.settings.policy, clock())


def test_a_supervisor_cannot_approve_their_own_case(
    wiring: Wiring,
    tools: ScreeningTools,
    world: World,
    supervisor: Actor,
    clock: Callable[[], datetime],
) -> None:
    case_id = open_case(wiring, supervisor, world.candidate("savchyn"))
    screen(wiring, tools, supervisor, case_id, clock)
    with wiring.sessions.begin() as session, pytest.raises(ForbiddenError, match="someone other"):
        cases.approve_case(session, supervisor, case_id, clock())


def test_analysts_see_only_their_own_cases(
    wiring: Wiring,
    world: World,
    analyst: Actor,
    supervisor: Actor,
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    from tests.integration.conftest import make_user
    from vetlab.services.users import Role

    other, _ = make_user(wiring, Role.ANALYST)
    with wiring.sessions() as session:
        with pytest.raises(NotFoundError):
            cases.visible_case(session, other, case_id)
        assert case_id not in {c.id for c in cases.list_cases(session, other)}
        assert case_id in {c.id for c in cases.list_cases(session, supervisor)}


def test_findings_are_validated(
    wiring: Wiring,
    tools: ScreeningTools,
    world: World,
    analyst: Actor,
    clock: Callable[[], datetime],
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("savchyn"))
    screen(wiring, tools, analyst, case_id, clock)
    evidence_id = matches_of(wiring, analyst, case_id)[0].evidence_id
    from vetlab.core.grading import Grade

    good = review.FindingInput(
        "adverse_court",
        "Справа",
        "Case",
        "Текст.",
        "Text.",
        Grade.parse("B3"),
        3,
        3,
        (evidence_id,),
    )
    with wiring.sessions.begin() as session:
        finding_id = review.add_finding(
            session, analyst, case_id, good, wiring.settings.policy, clock()
        )
    bad = [
        (good.__class__(**{**good.__dict__, "category": "gossip"}), "unknown risk category"),
        (good.__class__(**{**good.__dict__, "evidence_ids": (uuid.uuid4(),)}), "not evidence"),
        (good.__class__(**{**good.__dict__, "statement_en": " "}), "Ukrainian and English"),
        (good.__class__(**{**good.__dict__, "likelihood": 9}), "1 to 5"),
    ]
    for data, message in bad:
        with wiring.sessions.begin() as session, pytest.raises(InvalidInputError, match=message):
            review.update_finding(
                session, analyst, case_id, finding_id, data, wiring.settings.policy, clock()
            )
    with wiring.sessions.begin() as session:
        review.delete_finding(session, analyst, case_id, finding_id, clock())
        assert session.scalars(select(Finding).where(Finding.id == finding_id)).first() is None


def test_a_uk_director_is_followed_to_their_companies(
    wiring: Wiring, tools: ScreeningTools, analyst: Actor, clock: Callable[[], datetime]
) -> None:
    """A UK officer: the search hit is followed to the appointments, and the directorship
    nobody declared is reported."""
    from datetime import date

    from vetlab.services.cases import ConsentInput, NewCase, NewSubject

    subject = NewSubject(
        "Хейл", "Джонатан", None, "Hale", "Jonathan", date(1979, 11, 3), ("GB",), False
    )
    with wiring.sessions.begin() as session:
        case_id = cases.create_case(
            session,
            analyst,
            NewCase("Engineer", "Vetting (test)", "Consent", None, subject, ()),
            clock(),
        )
        cases.record_consent(
            session,
            analyst,
            case_id,
            ConsentInput(clock().date(), ("company_registers",), None),
            blobs=wiring.blobs,
            policy=wiring.settings.policy,
            now=clock(),
        )
    screen(wiring, tools, analyst, case_id, clock)
    officer = next(
        m for m in matches_of(wiring, analyst, case_id) if m.source == "gb_companies_house"
    )
    assert officer.band == "strong"
    assert officer.record["appointments"][0]["number"] == "ZZ482913"
    undisclosed = [
        c for c in checks_of(wiring, analyst, case_id) if c.code == "undisclosed_affiliation"
    ]
    assert [c.details["identifier"] for c in undisclosed] == ["GB-COH:ZZ482913"]
    assert undisclosed[0].match_id == officer.id


def test_a_claim_without_a_number_is_found_by_name(
    wiring: Wiring,
    tools: ScreeningTools,
    world: World,
    analyst: Actor,
    clock: Callable[[], datetime],
) -> None:
    from dataclasses import replace

    candidate = world.candidate("ostapchuk")
    unnumbered = replace(
        candidate,
        claims=tuple(replace(claim, registration_number=None) for claim in candidate.claims),
    )
    case_id = open_case(wiring, analyst, unnumbered)
    screen(wiring, tools, analyst, case_id, clock)
    registered = [
        c for c in checks_of(wiring, analyst, case_id) if c.code == "organisation_registered"
    ]
    assert registered[0].details["registered_on"] == "2014-07-01"
