"""Usernames, websites, the search plan and the search log over HTTP."""

from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient

from tests.integration.conftest import make_user
from tests.integration.helpers import now
from tests.integration.test_api import bearer, case_body
from vetlab.api.app import create_app
from vetlab.services.users import Role
from vetlab.settings import Settings
from vetlab.synthetic.server import HIBP_KEY, RunningServer
from vetlab.synthetic.world import World
from vetlab.wiring import Wiring

pytestmark = pytest.mark.usefixtures("imported")
SCOPES = ["company_registers", "domain_records", "online_accounts", "web_search"]


@pytest.fixture(scope="module")
def client(settings: Settings, server: RunningServer) -> Iterator[TestClient]:
    online = settings.model_copy(
        update={
            **server.presence_settings(),
            "wayback_archive_url": server.wayback,
            "wayback_web_url": server.wayback,
            "hibp_url": server.hibp,
            "hibp_api_key": SecretStr(HIBP_KEY),
            "http_pace": 0.0,
            "screening_per_minute": 20,
        }
    )
    with TestClient(create_app(online)) as test_client:
        yield test_client


@pytest.fixture
def key(wiring: Wiring) -> str:
    return make_user(wiring, Role.ANALYST)[1]


def body(world: World) -> dict[str, Any]:
    candidate = world.candidate("savchyn")
    case = case_body(world)
    case["subject"]["usernames"] = ["@vsavchyn"]
    for claim, given in zip(case["claims"], candidate.claims, strict=True):
        claim["website"] = given.website
    return case


def opened(client: TestClient, world: World, key: str, scopes: list[str] = SCOPES) -> str:
    response = client.post("/v1/cases", json=body(world), headers=bearer(key))
    assert response.status_code == 201, response.text
    case_id = str(response.json()["id"])
    consent = client.post(
        f"/v1/cases/{case_id}/consent",
        data={"given_on": now().date().isoformat(), "scopes": scopes},
        headers=bearer(key),
    )
    assert consent.status_code == 204, consent.text
    return case_id


def test_a_case_shows_its_usernames_and_employer_websites(
    client: TestClient, world: World, key: str
) -> None:
    case_id = opened(client, world, key)
    case = client.get(f"/v1/cases/{case_id}", headers=bearer(key)).json()
    assert [c["website"] for c in case["claims"]] == [
        "brightline-ledger.example",
        "datavector.example",
        "northgate-signals.example",
    ]
    assert [(i["kind"], i["value"], i["origin"]) for i in case["identifiers"]] == [
        ("domain", "brightline-ledger.example", "declared"),
        ("domain", "datavector.example", "declared"),
        ("domain", "northgate-signals.example", "declared"),
        ("username", "vsavchyn", "declared"),
    ]


def test_found_identifiers_are_added_with_a_note(
    client: TestClient, world: World, key: str, wiring: Wiring
) -> None:
    case_id = opened(client, world, key)
    path = f"/v1/cases/{case_id}/identifiers"
    found = {"kind": "username", "value": "veronika.s", "note": "Signed a forum post with it"}
    added = client.post(path, json=found, headers=bearer(key))
    assert added.status_code == 201, added.text
    assert (added.json()["origin"], added.json()["note"]) == ("found", found["note"])
    assert client.post(path, json=found, headers=bearer(key)).status_code == 409
    for broken, status in (
        (found | {"kind": "email"}, 422),
        (found | {"note": "x"}, 422),
        ({"kind": "domain", "value": "not a domain", "note": "From a slide"}, 422),
        (found | {"owner": "me"}, 422),
    ):
        assert client.post(path, json=broken, headers=bearer(key)).status_code == status
    other = make_user(wiring, Role.ANALYST)[1]
    assert client.post(path, json=found, headers=bearer(other)).status_code == 404
    assert client.get(path, headers=bearer(other)).status_code == 404
    assert client.get(path).status_code == 401
    listed = client.get(path, headers=bearer(key)).json()
    assert [i["value"] for i in listed if i["origin"] == "found"] == ["veronika.s"]


@pytest.mark.parametrize("path", ["identifiers", "websites", "search-plan", "search-log"])
def test_another_analyst_cannot_see_or_add_to_the_case(
    client: TestClient, world: World, key: str, wiring: Wiring, path: str
) -> None:
    case_id = opened(client, world, key)
    other = make_user(wiring, Role.ANALYST)[1]
    assert client.get(f"/v1/cases/{case_id}/{path}", headers=bearer(other)).status_code == 404
    assert client.get(f"/v1/cases/{case_id}/{path}").status_code == 401
    entry = {"kind": "search", "target": "bing", "outcome": "nothing_relevant", "query": "x"}
    response = client.post(f"/v1/cases/{case_id}/search-log", json=entry, headers=bearer(other))
    assert response.status_code == 404


def test_websites_and_accounts_come_from_the_screening(
    client: TestClient, world: World, key: str
) -> None:
    case_id = opened(client, world, key)
    websites = f"/v1/cases/{case_id}/websites"
    assert client.get(websites, headers=bearer(key)).json() == []
    screened = client.post(f"/v1/cases/{case_id}/screenings", headers=bearer(key))
    assert screened.status_code == 201, screened.text
    found = {site["domain"]: site for site in client.get(websites, headers=bearer(key)).json()}
    assert sorted(found) == [
        "brightline-ledger.example",
        "datavector.example",
        "northgate-signals.example",
    ]
    northgate = found["northgate-signals.example"]
    assert northgate["organisations"] == ["Northgate Signals Ltd"]
    assert northgate["registration"]["registered_on"] == "2021-06-09"
    assert [link["kind"] for link in northgate["archive_links"]] == ["first", "last", "calendar"]
    assert northgate["registration_evidence_id"] is not None
    matches = client.get(f"/v1/cases/{case_id}/matches", headers=bearer(key)).json()
    accounts = sorted((m["source"], m["band"]) for m in matches if m["target"] == "account")
    assert accounts == [("github", "weak"), ("gitlab", "strong")]
    sources = screened.json()["sources"]
    assert sources["gitlab"]["lookups"][0]["result"] == "found"


def test_the_search_plan_and_log_over_http(client: TestClient, world: World, key: str) -> None:
    case_id = opened(client, world, key)
    plan = client.get(f"/v1/cases/{case_id}/search-plan", headers=bearer(key))
    assert plan.status_code == 200, plan.text
    planned = plan.json()
    assert [e["id"] for e in planned["engines"]] == ["google", "bing", "duckduckgo", "brave"]
    first = planned["groups"][0]["queries"][0]
    assert first["text"] == '"Вероніка Савчин"'
    assert {r["engine"] for r in first["renderings"]} == {"google", "bing", "duckduckgo", "brave"}
    assert planned["unlogged_queries"] == sum(len(g["queries"]) for g in planned["groups"])
    profile = next(p for p in planned["profiles"] if p["platform"] == "dou")
    assert profile["url"] == "https://dou.ua/users/vsavchyn/"

    log = f"/v1/cases/{case_id}/search-log"
    entry = {"kind": "search", "target": "bing", "outcome": "nothing_relevant"}
    logged = client.post(log, json=entry | {"plan_key": first["key"]}, headers=bearer(key))
    assert logged.status_code == 201, logged.text
    assert logged.json()["query"] == '"Вероніка Савчин"'
    seen = client.post(
        log,
        json={
            "kind": "profile",
            "target": "dou",
            "outcome": "relevant",
            "plan_key": profile["key"],
            "note": "Profile lists the same employers as the CV",
        },
        headers=bearer(key),
    )
    assert seen.status_code == 201, seen.text
    for broken in (
        entry | {"outcome": "relevant", "query": "x"},
        entry | {"target": "yandex", "query": "x"},
        entry | {"plan_key": "NOT-A-KEY"},
        entry | {"query": "x", "run_by": "someone"},
    ):
        assert client.post(log, json=broken, headers=bearer(key)).status_code == 422
    listed = client.get(log, headers=bearer(key)).json()
    assert [(e["target"], e["outcome"]) for e in listed] == [
        ("bing", "nothing_relevant"),
        ("dou", "relevant"),
    ]
    again = client.get(f"/v1/cases/{case_id}/search-plan", headers=bearer(key)).json()
    assert again["groups"][0]["queries"][0]["logged"] is True
    assert again["unlogged_profiles"] == len(again["profiles"]) - 1


def test_searches_need_the_consent_to_cover_them(
    client: TestClient, world: World, key: str
) -> None:
    case_id = opened(client, world, key, ["company_registers"])
    assert client.get(f"/v1/cases/{case_id}/search-plan", headers=bearer(key)).status_code == 403
    entry = {"kind": "search", "target": "bing", "outcome": "nothing_relevant", "query": "x"}
    response = client.post(f"/v1/cases/{case_id}/search-log", json=entry, headers=bearer(key))
    assert response.status_code == 403


def test_the_report_shows_websites_usernames_and_searches(
    client: TestClient, world: World, key: str
) -> None:
    case_id = opened(client, world, key)
    client.post(f"/v1/cases/{case_id}/screenings", headers=bearer(key))
    client.post(
        f"/v1/cases/{case_id}/search-log",
        json={
            "kind": "search",
            "target": "google",
            "outcome": "relevant",
            "query": '"Veronika Savchyn" "Brightline"',
            "note": "An article about the settled suit",
        },
        headers=bearer(key),
    )
    client.post(
        f"/v1/cases/{case_id}/search-log",
        json={
            "kind": "profile",
            "target": "telegram",
            "outcome": "nothing_relevant",
            "query": "https://t.me/vsavchyn",
        },
        headers=bearer(key),
    )
    report = client.get(f"/v1/cases/{case_id}/report?language=en&format=html", headers=bearer(key))
    assert report.status_code == 200
    html = report.text
    for text in (
        "<h2>Websites</h2>",
        "datavector.example was registered on 2023-03-02, after the stated start 2017-04-01",
        "<h2>Usernames on platforms</h2>",
        "Usernames (declared)",
        "<h2>Searches run by hand</h2>",
        "not from the plan",
        "An article about the settled suit",
        "Account lookup on a platform",
        "vsavchyn (Victor Savchyn)",
        "https://t.me/vsavchyn",
        "Telegram",
    ):
        assert text in html
    ukrainian = client.get(
        f"/v1/cases/{case_id}/report?language=uk&format=html", headers=bearer(key)
    ).text
    assert "<h2>Пошук вручну</h2>" in ukrainian
    assert "Запис реєстру доменів" in ukrainian
