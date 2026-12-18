"""Monitoring, alerts and page captures over HTTP."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from pydantic import SecretStr
from starlette.testclient import TestClient

from tests.integration.conftest import FakeCapturer, make_user
from tests.integration.helpers import now
from tests.integration.test_api import bearer, case_body
from vetlab.api.app import create_app
from vetlab.services.users import Role
from vetlab.settings import Settings
from vetlab.synthetic.server import HIBP_KEY, RunningServer
from vetlab.synthetic.world import World
from vetlab.wiring import Wiring

pytestmark = pytest.mark.usefixtures("imported")
SCOPES = [
    "company_registers",
    "court_records",
    "sanctions_pep",
    "breach_exposure",
    "media",
    "web_pages",
]


@pytest.fixture(scope="module")
def media_settings(
    settings: Settings,
    server: RunningServer,
    world: World,
    tmp_path_factory: pytest.TempPathFactory,
) -> Settings:
    path = tmp_path_factory.mktemp("monitoring") / "monitoring.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "feeds": [
                    {"name": f.name, "url": server.feed(f.name, f.kind)} for f in world.media.feeds
                ],
                "telegram_channels": list(world.media.channels),
            }
        )
    )
    return settings.model_copy(
        update={
            "companies_house_url": server.companies_house,
            "courtlistener_url": server.courtlistener,
            "companies_house_api_key": SecretStr("synthetic"),
            "courtlistener_token": SecretStr("synthetic"),
            "hibp_url": server.hibp,
            "hibp_api_key": SecretStr(HIBP_KEY),
            "gdelt_url": server.gdelt,
            "telegram_url": server.telegram,
            "wayback_archive_url": server.wayback,
            "wayback_web_url": server.wayback,
            "monitoring_file": path,
            "http_pace": 0.0,
            "screening_per_minute": 10,
        }
    )


@pytest.fixture(scope="module")
def client(media_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(media_settings)) as test_client:
        yield test_client


def opened(client: TestClient, world: World, key: str, headers: dict[str, str]) -> str:
    body = case_body(world, key)
    body["subject"]["emails"] = [f"{key[0]}.{key}@mail.example"]
    case_id = str(client.post("/v1/cases", json=body, headers=headers).json()["id"])
    consent = client.post(
        f"/v1/cases/{case_id}/consent",
        data={"given_on": now().date().isoformat(), "scopes": SCOPES},
        headers=headers,
    )
    assert consent.status_code == 204
    return case_id


def test_monitoring_and_captures_over_http(
    client: TestClient, wiring: Wiring, world: World, server: RunningServer
) -> None:
    key = make_user(wiring, Role.ANALYST)[1]
    headers = bearer(key)
    case_id = opened(client, world, "savchyn", headers)
    assert client.get(f"/v1/cases/{case_id}", headers=headers).json()["subject"]["emails"] == [
        "s.savchyn@mail.example"
    ]
    assert client.get(f"/v1/cases/{case_id}/watch", headers=headers).status_code == 404
    watch = {
        "sources": ["gdelt", "feeds", "telegram"],
        "interval_hours": 12,
        "ends_on": (now().date() + timedelta(days=10)).isoformat(),
    }
    put = client.put(f"/v1/cases/{case_id}/watch", json=watch, headers=headers)
    assert put.status_code == 200, put.text
    assert put.json()["active"] is True
    run = client.post(f"/v1/cases/{case_id}/watch/runs", headers=headers)
    assert run.status_code == 201
    assert run.json()["new_hits"] == 2
    found = client.get(f"/v1/cases/{case_id}/hits", headers=headers).json()
    assert {h["source"] for h in found} == {"gdelt", "feeds"}
    alerts = [
        a for a in client.get("/v1/alerts", headers=headers).json() if a["case_id"] == case_id
    ]
    assert len(alerts) == 2
    assert alerts[0]["case_reference"].startswith("VET-")
    decided = client.post(
        f"/v1/cases/{case_id}/hits/{found[0]['id']}/decision",
        json={"relevant": True, "reason": "The same dispute as the court record."},
        headers=headers,
    )
    assert decided.json()["status"] == "relevant"
    pending = client.get(f"/v1/cases/{case_id}/hits?status=pending", headers=headers).json()
    assert len(pending) == 1

    # The server's own capturer opens public addresses only.
    page = server.page("profiles.example", "/in/veronika-savchyn")
    for internal in (
        page,
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1:8000/v1/me",
        "http://10.0.0.5/",
        "file:///etc/passwd",
    ):
        refused = client.post(
            f"/v1/cases/{case_id}/captures", json={"url": internal}, headers=headers
        )
        assert refused.status_code == 422, internal
    app_wiring: Wiring = client.app.state.wiring  # type: ignore[attr-defined]
    client.app.state.wiring = replace(  # type: ignore[attr-defined]
        app_wiring, captures=replace(app_wiring.captures, capturer=FakeCapturer(), wayback=None)
    )
    try:
        saved = client.post(
            f"/v1/cases/{case_id}/captures",
            json={"url": page, "hit_id": found[0]["id"], "archive": True},
            headers=headers,
        )
    finally:
        client.app.state.wiring = app_wiring  # type: ignore[attr-defined]
    assert saved.status_code == 201
    assert saved.json()["archive_state"] == "none"
    listed = client.get(f"/v1/cases/{case_id}/captures", headers=headers).json()
    assert [c["id"] for c in listed] == [saved.json()["id"]]
    html = client.get(f"/v1/cases/{case_id}/evidence/{listed[0]['html_id']}", headers=headers)
    assert html.headers["content-type"] == "application/octet-stream"
    assert html.headers["x-original-content-type"] == "text/html"
    assert client.delete(f"/v1/cases/{case_id}/watch", headers=headers).status_code == 204
    assert client.get(f"/v1/cases/{case_id}/watch", headers=headers).json()["active"] is False


def test_other_analysts_cannot_reach_a_case_s_monitoring(
    client: TestClient, wiring: Wiring, world: World
) -> None:
    owner = bearer(make_user(wiring, Role.ANALYST)[1])
    stranger = bearer(make_user(wiring, Role.ANALYST)[1])
    case_id = opened(client, world, "lishchynska", owner)
    for method, path in (
        ("GET", f"/v1/cases/{case_id}/watch"),
        ("POST", f"/v1/cases/{case_id}/watch/runs"),
        ("GET", f"/v1/cases/{case_id}/hits"),
        ("GET", f"/v1/cases/{case_id}/captures"),
    ):
        assert client.request(method, path, headers=stranger).status_code == 404


def test_watch_requests_are_checked(client: TestClient, wiring: Wiring, world: World) -> None:
    headers = bearer(make_user(wiring, Role.ANALYST)[1])
    case_id = opened(client, world, "lishchynska", headers)
    for body in (
        {"sources": ["twitter"], "interval_hours": 12, "ends_on": now().date().isoformat()},
        {"sources": ["gdelt"], "interval_hours": 0, "ends_on": now().date().isoformat()},
        {"sources": ["gdelt"], "interval_hours": 12, "ends_on": "2020-01-01"},
        {"sources": ["gdelt"], "interval_hours": 12, "ends_on": "2027-01-01", "owner": "x"},
    ):
        response = client.put(f"/v1/cases/{case_id}/watch", json=body, headers=headers)
        assert response.status_code == 422, body
    assert client.post(f"/v1/cases/{case_id}/watch/runs", headers=headers).status_code == 409


def test_breach_screening_runs_through_the_api(
    client: TestClient, wiring: Wiring, world: World, tmp_path: Path
) -> None:
    headers = bearer(make_user(wiring, Role.ANALYST)[1])
    body = case_body(world, "ostapchuk")
    body["subject"]["emails"] = ["t.ostapchuk@mail.example"]
    case_id = client.post("/v1/cases", json=body, headers=headers).json()["id"]
    client.post(
        f"/v1/cases/{case_id}/consent",
        data={"given_on": now().date().isoformat(), "scopes": SCOPES},
        headers=headers,
    )
    screened = client.post(f"/v1/cases/{case_id}/screenings", headers=headers).json()
    assert screened["sources"]["hibp"] == {"status": "ok", "matches": 1}
    matches = client.get(f"/v1/cases/{case_id}/matches", headers=headers).json()
    assert [m["record"]["email"] for m in matches if m["source"] == "hibp"] == [
        "t.ostapchuk@mail.example"
    ]
