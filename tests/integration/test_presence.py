"""Websites, usernames, the search plan and the search log, through the services."""

import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime
from typing import Any

import pytest
from sqlalchemy import select

from tests.integration.helpers import (
    REGISTER_SCOPES,
    checks_of,
    decide,
    matches_of,
    new_case,
    now,
    open_case,
    screen,
)
from vetlab.core.claims import CheckCode
from vetlab.core.graph import Basis, LinkStatus
from vetlab.core.search import parse_template
from vetlab.db.tables import AuditEntry, Claim, Identifier, Screening, WebsiteRecord
from vetlab.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from vetlab.services import cases, identifiers, review, searches
from vetlab.services.cases import NewCase
from vetlab.services.graph import case_graph
from vetlab.services.identifiers import MAX_IDENTIFIERS, IdentifierKind, NewIdentifier
from vetlab.services.presence import PresenceTools, website_views
from vetlab.services.reports import build_report
from vetlab.services.screening import ScreeningTools
from vetlab.services.searches import LogKind, LogOutcome, NewLogEntry
from vetlab.services.users import Actor
from vetlab.sources import accounts, crtsh, rdap, wayback
from vetlab.sources.http import HttpSource
from vetlab.synthetic.server import RunningServer
from vetlab.synthetic.world import Candidate, World
from vetlab.wiring import Wiring

pytestmark = pytest.mark.usefixtures("imported")
PRESENCE_SCOPES = (*REGISTER_SCOPES, "domain_records", "online_accounts", "web_search")
PLATFORMS = (
    accounts.GitHub,
    accounts.GitLab,
    accounts.Codeberg,
    accounts.Bluesky,
    accounts.Mastodon,
    accounts.HackerNews,
)


@pytest.fixture(scope="module")
def presence_tools(
    tools: ScreeningTools, server: RunningServer, clients: Callable[..., HttpSource]
) -> ScreeningTools:
    archive = wayback.Wayback(
        clients(wayback.SOURCE),
        can_save=False,
        archive_url=server.wayback,
        web_url=server.wayback,
    )
    return replace(
        tools,
        presence=PresenceTools(
            rdap=rdap.Rdap(clients(rdap.SOURCE), bootstrap_url=server.rdap_bootstrap),
            crtsh=crtsh.CrtSh(clients(crtsh.SOURCE, server.crtsh)),
            wayback=archive,
            accounts={
                kind.platform: kind(clients(kind.platform, server.platform(kind.platform)))
                for kind in PLATFORMS
            },
        ),
    )


def declared(candidate: Candidate, *profiles: str) -> NewCase:
    """The candidate's case with the usernames and websites the world gives them."""
    case = new_case(candidate)
    return replace(
        case,
        subject=replace(case.subject, usernames=candidate.usernames, profiles=profiles),
        claims=tuple(
            replace(claim, website=given.website)
            for claim, given in zip(case.claims, candidate.claims, strict=True)
        ),
    )


def opened(
    wiring: Wiring,
    analyst: Actor,
    case: NewCase,
    scopes: tuple[str, ...] = PRESENCE_SCOPES,
) -> uuid.UUID:
    with wiring.sessions.begin() as session:
        case_id = cases.create_case(session, analyst, case, now())
        cases.record_consent(
            session,
            analyst,
            case_id,
            cases.ConsentInput(now().date(), scopes, None),
            blobs=wiring.blobs,
            policy=wiring.settings.policy,
            now=now(),
        )
    return case_id


def identifiers_of(wiring: Wiring, case_id: uuid.UUID) -> list[tuple[str, str, str]]:
    with wiring.sessions() as session:
        rows = session.scalars(
            select(Identifier).where(Identifier.case_id == case_id).order_by(Identifier.value)
        )
        return [(row.kind, row.value, row.origin) for row in rows]


def outcomes(wiring: Wiring, screening_id: uuid.UUID) -> dict[str, dict[str, Any]]:
    with wiring.sessions() as session:
        return dict(session.get_one(Screening, screening_id).sources)


# Intake


def test_intake_keeps_declared_usernames_and_employer_websites(
    wiring: Wiring, world: World, analyst: Actor
) -> None:
    case = declared(
        world.candidate("savchyn"),
        "https://github.com/VSavchyn",  # the same name in other letters: kept once
        "https://t.me/veronika_savchyn",
        "https://profiles.example/in/vsavchyn",
    )
    case_id = opened(wiring, analyst, case)
    assert identifiers_of(wiring, case_id) == [
        ("domain", "brightline-ledger.example", "declared"),
        ("domain", "datavector.example", "declared"),
        ("domain", "northgate-signals.example", "declared"),
        ("username", "veronika_savchyn", "declared"),
        ("username", "vsavchyn", "declared"),
    ]
    with wiring.sessions() as session:
        websites = session.scalars(
            select(Claim.website).where(Claim.case_id == case_id).order_by(Claim.start_date)
        ).all()
        audit = session.scalars(
            select(AuditEntry.details).where(
                AuditEntry.case_id == case_id, AuditEntry.action == "case.created"
            )
        ).one()
    assert websites == [
        "brightline-ledger.example",
        "datavector.example",
        "northgate-signals.example",  # "https://northgate-signals.example/about" as given
    ]
    assert audit["identifiers"] == 5


def test_two_claims_at_one_employer_share_its_website(
    wiring: Wiring, world: World, analyst: Actor
) -> None:
    case = new_case(world.candidate("ostapchuk"))
    claim = replace(case.claims[0], website="altair-eng.example")
    later = replace(
        claim, start=date(2021, 11, 2), end=None, website="https://www.altair-eng.example/"
    )
    case_id = opened(wiring, analyst, replace(case, claims=(claim, later)))
    assert identifiers_of(wiring, case_id) == [("domain", "altair-eng.example", "declared")]


@pytest.mark.parametrize(
    ("subject", "claim_website", "message"),
    [
        ({"usernames": ("bad name",)}, None, "not a username"),
        ({"usernames": tuple(f"u{i}" for i in range(11))}, None, "at most 10 usernames"),
        ({}, "not a domain", "not a domain name"),
    ],
)
def test_intake_refuses_identifiers_it_cannot_read(
    wiring: Wiring,
    world: World,
    analyst: Actor,
    subject: dict[str, object],
    claim_website: str | None,
    message: str,
) -> None:
    case = new_case(world.candidate("ostapchuk"))
    broken = replace(
        case,
        subject=replace(case.subject, **subject),  # type: ignore[arg-type]
        claims=tuple(replace(c, website=claim_website) for c in case.claims),
    )
    with wiring.sessions.begin() as session, pytest.raises(InvalidInputError, match=message):
        cases.create_case(session, analyst, broken, now())


# Screening


def test_screening_compares_each_employer_website_with_the_stated_period(
    wiring: Wiring,
    world: World,
    analyst: Actor,
    presence_tools: ScreeningTools,
    clock: Callable[[], datetime],
) -> None:
    case_id = opened(wiring, analyst, declared(world.candidate("savchyn")))
    screening_id = screen(wiring, presence_tools, analyst, case_id, clock)
    sources = outcomes(wiring, screening_id)
    assert {s: sources[s]["status"] for s in ("rdap", "crtsh", "wayback")} == dict.fromkeys(
        ("rdap", "crtsh", "wayback"), "ok"
    )
    assert sources["rdap"]["matches"] == 3
    website_checks = sorted(
        (check.details["website"], check.code, check.outcome)
        for check in checks_of(wiring, analyst, case_id)
        if check.code.startswith("website_")
    )
    assert website_checks == [
        ("brightline-ledger.example", "website_active_in_period", "confirmed"),
        ("datavector.example", "website_no_activity_in_period", "not_verifiable"),
        ("datavector.example", "website_registered_after_start", "discrepancy"),
        ("northgate-signals.example", "website_active_in_period", "confirmed"),
        ("northgate-signals.example", "website_registered_after_start", "discrepancy"),
    ]
    with wiring.sessions() as session:
        records = session.scalars(
            select(WebsiteRecord).where(WebsiteRecord.screening_id == screening_id)
        ).all()
        assert {r.domain for r in records} == {
            "brightline-ledger.example",
            "datavector.example",
            "northgate-signals.example",
        }
        datavector = next(r for r in records if r.domain == "datavector.example")
        assert datavector.registration is not None
        assert datavector.registration["registered_on"] == "2023-03-02"
        assert datavector.certificates is not None
        assert datavector.certificates["count"] == 3
        assert datavector.archive is not None
        assert datavector.archive["links"]["first"].endswith("/web/20230515/datavector.example")
        assert None not in (
            datavector.registration_evidence_id,
            datavector.certificates_evidence_id,
            datavector.archive_evidence_id,
        )


def test_accounts_under_the_usernames_become_matches_for_the_analyst(
    wiring: Wiring,
    world: World,
    analyst: Actor,
    presence_tools: ScreeningTools,
    clock: Callable[[], datetime],
) -> None:
    case_id = opened(wiring, analyst, declared(world.candidate("savchyn")))
    screening_id = screen(wiring, presence_tools, analyst, case_id, clock)
    found = {
        (m.source, m.record["display_name"]): m
        for m in matches_of(wiring, analyst, case_id)
        if m.target == "account"
    }
    assert {key: m.band for key, m in found.items()} == {
        ("github", "Victor Savchyn"): "weak",
        ("gitlab", "Veronika Savchyn"): "strong",
    }
    assert found[("gitlab", "Veronika Savchyn")].record_ref == "gitlab:vsavchyn"
    sources = outcomes(wiring, screening_id)
    lookups = {s: sources[s]["lookups"] for s in ("github", "codeberg", "hackernews")}
    assert [x["result"] for x in lookups["github"]] == ["found"]
    assert [x["result"] for x in lookups["codeberg"]] == ["not_found"]
    assert all("evidence_id" in x for x in lookups["hackernews"])

    # A decision carries over to the same account found again.
    decide(wiring, analyst, case_id, found[("gitlab", "Veronika Savchyn")], True, clock)
    screen(wiring, presence_tools, analyst, case_id, clock)
    again = [m for m in matches_of(wiring, analyst, case_id) if m.source == "gitlab"]
    assert [m.status for m in again] == ["confirmed"]


def test_names_a_platform_does_not_allow_are_not_sent_to_it(
    wiring: Wiring,
    world: World,
    analyst: Actor,
    presence_tools: ScreeningTools,
    clock: Callable[[], datetime],
) -> None:
    case = new_case(world.candidate("ostapchuk"))
    case_id = opened(
        wiring, analyst, replace(case, subject=replace(case.subject, usernames=("t.ostapchuk",)))
    )
    sources = outcomes(wiring, screen(wiring, presence_tools, analyst, case_id, clock))
    results = {
        s: [x["result"] for x in sources[s]["lookups"]] for s in ("github", "mastodon", "gitlab")
    }
    assert results == {
        "github": ["not_applicable"],
        "mastodon": ["not_applicable"],
        "gitlab": ["not_found"],
    }


def test_presence_sources_wait_for_consent_and_for_something_to_look_up(
    wiring: Wiring,
    world: World,
    analyst: Actor,
    presence_tools: ScreeningTools,
    clock: Callable[[], datetime],
) -> None:
    outside = opened(wiring, analyst, declared(world.candidate("savchyn")), REGISTER_SCOPES)
    sources = outcomes(wiring, screen(wiring, presence_tools, analyst, outside, clock))
    assert {sources[s]["reason"] for s in ("rdap", "crtsh", "wayback", "github")} == {
        "outside_consent"
    }
    assert not [c for c in checks_of(wiring, analyst, outside) if c.code.startswith("website_")]

    empty = opened(wiring, analyst, new_case(world.candidate("ostapchuk")))
    sources = outcomes(wiring, screen(wiring, presence_tools, analyst, empty, clock))
    assert sources["rdap"]["reason"] == "no_websites"
    assert sources["gitlab"]["reason"] == "no_usernames"

    unwired = opened(wiring, analyst, declared(world.candidate("ostapchuk")))
    sources = outcomes(
        wiring,
        screen(wiring, replace(presence_tools, presence=PresenceTools()), analyst, unwired, clock),
    )
    assert {sources[s]["reason"] for s in ("rdap", "crtsh", "wayback", "github")} == {
        "not_configured"
    }


def test_a_zone_without_rdap_and_an_archive_not_configured_show_as_such(
    wiring: Wiring,
    world: World,
    analyst: Actor,
    presence_tools: ScreeningTools,
    clock: Callable[[], datetime],
) -> None:
    case = new_case(world.candidate("ostapchuk"))
    case_id = opened(
        wiring, analyst, replace(case, subject=replace(case.subject, usernames=("TOstapchuk",)))
    )
    found = NewIdentifier(IdentifierKind.DOMAIN, "altair-engineering.com", "From a trade fair")
    with wiring.sessions.begin() as session:
        identifiers.add_identifier(session, analyst, case_id, found, now())
    no_archive = replace(presence_tools.presence, wayback=None)
    screening_id = screen(
        wiring, replace(presence_tools, presence=no_archive), analyst, case_id, clock
    )
    sources = outcomes(wiring, screening_id)
    assert (sources["rdap"]["status"], sources["rdap"]["matches"]) == ("ok", 0)
    assert sources["wayback"]["reason"] == "not_configured"
    with wiring.sessions.begin() as session:
        (site,) = website_views(session, case_id, screening_id)
        assert (site.record.registration, site.record.archive, site.archive_links) == (
            None,
            None,
            (),
        )
        assert site.organisations == ()
        data = build_report(session, analyst, case_id, wiring.settings.policy, now(), wiring.blobs)
    assert [(w.domain, w.registry, w.archive_months) for w in data.websites] == [
        ("altair-engineering.com", "no_service", None)
    ]
    github = next(m for m in data.matches if m.source.en == "GitHub")
    assert ("looked_up_as", "TOstapchuk") in github.facts
    assert data.accounts[0].username == "TOstapchuk"


def test_a_failed_source_leaves_the_others_and_the_checks_standing(
    wiring: Wiring,
    world: World,
    analyst: Actor,
    presence_tools: ScreeningTools,
    clients: Callable[..., HttpSource],
    clock: Callable[[], datetime],
) -> None:
    closed = crtsh.CrtSh(clients(crtsh.SOURCE, "http://127.0.0.1:9"))
    broken = replace(presence_tools, presence=replace(presence_tools.presence, crtsh=closed))
    case_id = opened(wiring, analyst, declared(world.candidate("savchyn")))
    screening_id = screen(wiring, broken, analyst, case_id, clock)
    sources = outcomes(wiring, screening_id)
    assert sources["crtsh"]["status"] == "failed"
    assert sources["rdap"]["status"] == "ok"
    with wiring.sessions() as session:
        records = session.scalars(
            select(WebsiteRecord).where(WebsiteRecord.screening_id == screening_id)
        ).all()
    assert {r.certificates is None for r in records} == {True}
    assert {r.archive is not None for r in records} == {True}
    codes = {c.code for c in checks_of(wiring, analyst, case_id)}
    assert CheckCode.WEBSITE_REGISTERED_AFTER_START in codes


def test_website_discrepancies_are_drafted_as_possible_and_leave_the_role_link_alone(
    wiring: Wiring,
    world: World,
    analyst: Actor,
    presence_tools: ScreeningTools,
    clock: Callable[[], datetime],
) -> None:
    case = declared(world.candidate("ostapchuk"))
    late = replace(case.claims[0], website="datavector.example")  # registered in 2023
    case_id = opened(wiring, analyst, replace(case, claims=(late,)))
    screen(wiring, presence_tools, analyst, case_id, clock)
    for match in matches_of(wiring, analyst, case_id):
        decide(wiring, analyst, case_id, match, False, clock)
    with wiring.sessions.begin() as session:
        review.draft_findings(session, analyst, case_id, wiring.settings.policy, now())
        findings = review.list_findings(session, analyst, case_id)
        graph = case_graph(session, analyst, case_id, wiring.settings.policy, wiring.blobs).graph
    website = [f for f in findings if f.title_en == "Website registered after the stated start"]
    assert len(website) == 1
    assert (website[0].reliability, website[0].credibility, website[0].category) == (
        "B",
        3,
        "identity",
    )
    claim_links = [
        link.status for edge in graph.edges for link in edge.links if link.basis is Basis.CLAIM
    ]
    assert claim_links
    assert LinkStatus.CONTRADICTED not in claim_links


# Found identifiers


def test_the_analyst_adds_what_they_found_with_where_they_found_it(
    wiring: Wiring, world: World, analyst: Actor, supervisor: Actor
) -> None:
    case_id = opened(wiring, analyst, declared(world.candidate("ostapchuk")))
    found = NewIdentifier(IdentifierKind.DOMAIN, "https://Borei-Tech.example/", "From the news")
    with wiring.sessions.begin() as session:
        added = identifiers.add_identifier(session, analyst, case_id, found, now())
        assert (added.value, added.origin) == ("borei-tech.example", "found")
    with wiring.sessions.begin() as session, pytest.raises(ConflictError, match="already has"):
        identifiers.add_identifier(session, analyst, case_id, found, now())
    upper = NewIdentifier(IdentifierKind.USERNAME, "TOSTAPCHUK", "Same name, other letters")
    with wiring.sessions.begin() as session, pytest.raises(ConflictError, match="already has"):
        identifiers.add_identifier(session, analyst, case_id, upper, now())
    short = NewIdentifier(IdentifierKind.USERNAME, "taras_o", "x")
    with wiring.sessions.begin() as session, pytest.raises(InvalidInputError, match="note"):
        identifiers.add_identifier(session, analyst, case_id, short, now())
    with wiring.sessions() as session:
        listed = identifiers.list_identifiers(session, supervisor, case_id)
        audit = session.scalars(
            select(AuditEntry.details).where(
                AuditEntry.case_id == case_id, AuditEntry.action == "identifier.added"
            )
        ).all()
    assert [(i.kind, i.value) for i in listed] == [
        ("domain", "altair-eng.example"),
        ("domain", "borei-tech.example"),
        ("username", "tostapchuk"),
    ]
    assert audit == [{"identifier_id": str(added.id), "kind": "domain"}]


def test_found_identifiers_have_a_limit_and_respect_who_may_see_the_case(
    wiring: Wiring, world: World, analyst: Actor, clock: Callable[[], datetime]
) -> None:
    case_id = opened(wiring, analyst, new_case(world.candidate("lishchynska")))
    with wiring.sessions.begin() as session:
        for number in range(MAX_IDENTIFIERS):
            new = NewIdentifier(IdentifierKind.USERNAME, f"name{number}", "Seen on a forum")
            identifiers.add_identifier(session, analyst, case_id, new, now())
    extra = NewIdentifier(IdentifierKind.USERNAME, "one_more", "Seen on a forum")
    with wiring.sessions.begin() as session, pytest.raises(InvalidInputError, match="at most"):
        identifiers.add_identifier(session, analyst, case_id, extra, now())
    stranger = replace(analyst, id=uuid.uuid4())
    with wiring.sessions.begin() as session, pytest.raises(NotFoundError):
        identifiers.add_identifier(session, stranger, case_id, extra, now())


# Search plan and log


def test_the_plan_covers_names_employers_websites_and_usernames(
    wiring: Wiring, world: World, analyst: Actor
) -> None:
    case_id = opened(wiring, analyst, declared(world.candidate("lishchynska")))
    with wiring.sessions() as session:
        plan = searches.case_plan(session, analyst, case_id, wiring.settings.policy)
    texts = {t.id: [q.text for q in queries] for t, queries in plan.searches.groups}
    assert texts["name"] == [
        '"Оксана Ліщинська"',
        '"Ліщинська Оксана Ігорівна"',
        '"Oksana Lishchynska"',
    ]
    assert 'site:sivert-data.example "Lishchynska"' in texts["surname_on_employer_site"]
    assert texts["username_mentions"] == ['"olishchynska"']
    assert texts["professional_profile"] == ['"Oksana Lishchynska" site:linkedin.com']
    everything = " ".join(t for group in texts.values() for t in group)
    assert "1991" not in everything
    assert "@" not in everything
    assert {link.platform.id for link in plan.profiles} >= {"telegram", "linkedin", "dou"}
    assert not {link.platform.id for link in plan.profiles} & {"github", "gitlab"}
    assert plan.unlogged_queries == len(plan.query_keys)


def test_searches_are_logged_from_the_plan_or_as_run(
    wiring: Wiring, world: World, analyst: Actor, supervisor: Actor
) -> None:
    policy = wiring.settings.policy
    case_id = opened(wiring, analyst, declared(world.candidate("lishchynska")))
    with wiring.sessions() as session:
        plan = searches.case_plan(session, analyst, case_id, policy)
    query = plan.searches.groups[0][1][0]
    link = next(link for link in plan.profiles if link.platform.id == "telegram")
    entries = [
        NewLogEntry(LogKind.SEARCH, "bing", LogOutcome.NOTHING_RELEVANT, plan_key=query.key),
        NewLogEntry(
            LogKind.PROFILE, "telegram", LogOutcome.RELEVANT, plan_key=link.key, note="Her channel"
        ),
        NewLogEntry(LogKind.SEARCH, "google", LogOutcome.NOTHING_RELEVANT, '"Ліщина Консалт"'),
    ]
    with wiring.sessions.begin() as session:
        for entry in entries:
            searches.log_search(session, analyst, case_id, entry, policy, now())
    with wiring.sessions() as session:
        logged = searches.search_log(session, supervisor, case_id)
        plan = searches.case_plan(session, analyst, case_id, policy)
    assert [(e.target, e.query, e.plan_key is not None) for e in logged] == [
        ("bing", '"Оксана Ліщинська"', True),
        ("telegram", "https://t.me/olishchynska", True),
        ("google", '"Ліщина Консалт"', False),
    ]
    assert plan.unlogged_queries == len(plan.query_keys) - 1
    assert plan.unlogged_profiles == len(plan.profiles) - 1


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        (NewLogEntry(LogKind.SEARCH, "yandex", LogOutcome.NOTHING_RELEVANT, "x"), "one of"),
        (NewLogEntry(LogKind.PROFILE, "vk", LogOutcome.NOTHING_RELEVANT, "x"), "one of"),
        (NewLogEntry(LogKind.SEARCH, "bing", LogOutcome.RELEVANT, "x"), "what was relevant"),
        (NewLogEntry(LogKind.SEARCH, "bing", LogOutcome.NOTHING_RELEVANT), "give the query"),
        (
            NewLogEntry(LogKind.SEARCH, "bing", LogOutcome.NOTHING_RELEVANT, plan_key="0" * 16),
            "no such query",
        ),
        (
            NewLogEntry(LogKind.PROFILE, "x", LogOutcome.NOTHING_RELEVANT, plan_key="0" * 16),
            "no such profile",
        ),
        (NewLogEntry(LogKind.SEARCH, "bing", LogOutcome.NOTHING_RELEVANT, "x" * 2049), "at most"),
        (
            NewLogEntry(LogKind.SEARCH, "bing", LogOutcome.NOTHING_RELEVANT, "x", note="no"),
            "3 to 2000",
        ),
    ],
)
def test_log_entries_that_cannot_be_right_are_refused(
    wiring: Wiring, world: World, analyst: Actor, entry: NewLogEntry, message: str
) -> None:
    case_id = opened(wiring, analyst, declared(world.candidate("lishchynska")))
    with wiring.sessions.begin() as session, pytest.raises(InvalidInputError, match=message):
        searches.log_search(session, analyst, case_id, entry, wiring.settings.policy, now())


def test_a_query_an_engine_is_not_offered_cannot_be_logged_from_the_plan(
    wiring: Wiring, world: World, analyst: Actor
) -> None:
    titled = parse_template("titles", {"en": "t"}, '"{name}" intitle:resume')
    policy = replace(wiring.settings.policy, searches=(titled,))
    case_id = opened(wiring, analyst, declared(world.candidate("lishchynska")))
    with wiring.sessions() as session:
        plan = searches.case_plan(session, analyst, case_id, policy)
    key = plan.searches.groups[0][1][0].key
    entry = NewLogEntry(LogKind.SEARCH, "google", LogOutcome.NOTHING_RELEVANT, plan_key=key)
    with wiring.sessions.begin() as session, pytest.raises(InvalidInputError, match="intitle"):
        searches.log_search(session, analyst, case_id, entry, policy, now())


def test_web_searches_need_a_consent_that_covers_them(
    wiring: Wiring, world: World, analyst: Actor
) -> None:
    case_id = open_case(wiring, analyst, world.candidate("lishchynska"), REGISTER_SCOPES)
    with wiring.sessions() as session, pytest.raises(ForbiddenError, match="web searches"):
        searches.case_plan(session, analyst, case_id, wiring.settings.policy)
    entry = NewLogEntry(LogKind.SEARCH, "bing", LogOutcome.NOTHING_RELEVANT, "x")
    with wiring.sessions.begin() as session, pytest.raises(ForbiddenError, match="web searches"):
        searches.log_search(session, analyst, case_id, entry, wiring.settings.policy, now())
