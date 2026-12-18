"""The HTTP API: authentication, access rules, the workflow and the files it serves."""

import hashlib
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient

from tests.integration.conftest import make_user
from vetlab.api.app import create_app
from vetlab.services.users import Role
from vetlab.settings import Settings
from vetlab.synthetic.server import RunningServer
from vetlab.synthetic.world import World
from vetlab.wiring import Wiring

pytestmark = pytest.mark.usefixtures("imported")


@pytest.fixture(scope="module")
def api_settings(settings: Settings, server: RunningServer) -> Settings:
    return settings.model_copy(
        update={
            "companies_house_url": server.companies_house,
            "courtlistener_url": server.courtlistener,
            "companies_house_api_key": SecretStr("synthetic"),
            "courtlistener_token": SecretStr("synthetic"),
            "screening_per_minute": 3,
        }
    )


@pytest.fixture(scope="module")
def client(api_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(api_settings)) as test_client:
        yield test_client


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


@pytest.fixture
def analyst_key(wiring: Wiring) -> str:
    return make_user(wiring, Role.ANALYST)[1]


@pytest.fixture
def supervisor_key(wiring: Wiring) -> str:
    return make_user(wiring, Role.SUPERVISOR)[1]


def case_body(world: World, key: str = "savchyn", **changes: Any) -> dict[str, Any]:
    candidate = world.candidate(key)
    body: dict[str, Any] = {
        "position": candidate.position,
        "purpose": "Pre-employment vetting",
        "legal_basis": "Written consent",
        "subject": {
            "surname": candidate.surname,
            "given_name": candidate.given_name,
            "patronymic": candidate.patronymic,
            "surname_latin": candidate.surname_latin,
            "given_name_latin": candidate.given_name_latin,
            "birth_date": candidate.birth_date.isoformat(),
            "citizenships": list(candidate.citizenships),
            "declared_no_interests": candidate.declared_no_interests,
        },
        "claims": [
            {
                "organisation": c.organisation,
                "country": c.country,
                "registration_number": c.registration_number,
                "role": c.role,
                "position_title": c.position_title,
                "start": c.start.isoformat(),
                "end": c.end.isoformat() if c.end else None,
            }
            for c in candidate.claims
        ],
    }
    body.update(changes)
    return body


def create(client: TestClient, key: str, body: dict[str, Any]) -> str:
    response = client.post("/v1/cases", json=body, headers=bearer(key))
    assert response.status_code == 201, response.text
    case_id: str = response.json()["id"]
    return case_id


def consent(client: TestClient, key: str, case_id: str) -> None:
    response = client.post(
        f"/v1/cases/{case_id}/consent",
        headers=bearer(key),
        data={
            "given_on": "2026-12-01",
            "scopes": ["sanctions_pep", "company_registers", "court_records"],
        },
        files={"document": ("consent.pdf", b"%PDF-1.7 signed", "application/pdf")},
    )
    assert response.status_code == 204, response.text


@pytest.mark.parametrize("header", [None, "Bearer vl_not-a-key", "Basic abc", "Bearer "])
def test_requests_without_a_valid_key_are_refused(client: TestClient, header: str | None) -> None:
    response = client.get("/v1/cases", headers={"Authorization": header} if header else {})
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_responses_carry_security_headers_and_health_needs_no_key(client: TestClient) -> None:
    response = client.get("/health/ready")
    assert response.json() == {"status": "ok"}
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]


def test_fields_the_api_does_not_offer_are_refused(
    client: TestClient, analyst_key: str, world: World
) -> None:
    for body in (
        case_body(world, status="approved"),
        case_body(world, owner_id=str(uuid.uuid4())),
        case_body(world, subject={**case_body(world)["subject"], "citizenships": ["ua"]}),
    ):
        response = client.post("/v1/cases", json=body, headers=bearer(analyst_key))
        assert response.status_code == 422


def test_other_analysts_get_not_found_and_supervisors_see_the_case(
    client: TestClient,
    wiring: Wiring,
    analyst_key: str,
    supervisor_key: str,
    world: World,
) -> None:
    case_id = create(client, analyst_key, case_body(world))
    other = make_user(wiring, Role.ANALYST)[1]
    for path in ("", "/matches", "/findings", "/checks", "/report?format=html"):
        assert client.get(f"/v1/cases/{case_id}{path}", headers=bearer(other)).status_code == 404
    assert client.post(f"/v1/cases/{case_id}/screenings", headers=bearer(other)).status_code == 404
    assert client.get(f"/v1/cases/{case_id}", headers=bearer(supervisor_key)).status_code == 200
    assert client.get(f"/v1/cases/{uuid.uuid4()}", headers=bearer(analyst_key)).status_code == 404


def test_the_whole_workflow_over_http(
    client: TestClient, analyst_key: str, supervisor_key: str, world: World
) -> None:
    case_id = create(client, analyst_key, case_body(world))
    assert (
        client.post(f"/v1/cases/{case_id}/screenings", headers=bearer(analyst_key)).status_code
        == 409
    )  # no consent yet
    consent(client, analyst_key, case_id)
    screened = client.post(f"/v1/cases/{case_id}/screenings", headers=bearer(analyst_key))
    assert screened.status_code == 201
    assert screened.json()["sources"]["us_courtlistener"]["status"] == "ok"
    matches = client.get(f"/v1/cases/{case_id}/matches", headers=bearer(analyst_key)).json()
    for match in matches:
        decision = {
            "confirm": "Brightline" in match["record"]["case_name"],
            "reason": "Checked against the candidate's CV and the docket.",
        }
        response = client.post(
            f"/v1/cases/{case_id}/matches/{match['id']}/decision",
            json=decision,
            headers=bearer(analyst_key),
        )
        assert response.status_code == 200
    drafted = client.post(f"/v1/cases/{case_id}/findings/draft", headers=bearer(analyst_key))
    assert drafted.json()["created"] == 5
    findings = client.get(f"/v1/cases/{case_id}/findings", headers=bearer(analyst_key)).json()
    assert {f["level"] for f in findings} == {"high", "medium"}
    assert (
        client.post(f"/v1/cases/{case_id}/approval", headers=bearer(analyst_key)).status_code == 403
    )
    assert (
        client.post(f"/v1/cases/{case_id}/approval", headers=bearer(supervisor_key)).status_code
        == 204
    )
    pdf = client.get(
        f"/v1/cases/{case_id}/report?language=en&format=pdf", headers=bearer(analyst_key)
    )
    assert pdf.content.startswith(b"%PDF-")
    assert "-draft" not in pdf.headers["Content-Disposition"]
    html = client.get(
        f"/v1/cases/{case_id}/report?language=uk&format=html", headers=bearer(analyst_key)
    ).text
    assert "ЧЕРНЕТКА" not in html
    assert "Brightline Ledger Inc. v. Savchyn" in html
    assert (
        client.post(f"/v1/cases/{case_id}/findings/draft", headers=bearer(analyst_key)).status_code
        == 409
    )


def test_evidence_downloads_match_their_hash(
    client: TestClient, analyst_key: str, world: World
) -> None:
    case_id = create(client, analyst_key, case_body(world, key="lishchynska"))
    consent(client, analyst_key, case_id)
    client.post(f"/v1/cases/{case_id}/screenings", headers=bearer(analyst_key))
    match = client.get(f"/v1/cases/{case_id}/matches", headers=bearer(analyst_key)).json()[0]
    response = client.get(
        f"/v1/cases/{case_id}/evidence/{match['evidence_id']}", headers=bearer(analyst_key)
    )
    assert response.status_code == 200
    assert hashlib.sha256(response.content).hexdigest() == response.headers["X-Content-SHA256"]
    assert response.headers["Content-Type"] == "application/octet-stream"
    other_case = create(client, analyst_key, case_body(world))
    assert (
        client.get(
            f"/v1/cases/{other_case}/evidence/{match['evidence_id']}", headers=bearer(analyst_key)
        ).status_code
        == 404
    )


def test_a_consent_document_must_be_what_it_says(
    client: TestClient, analyst_key: str, world: World
) -> None:
    case_id = create(client, analyst_key, case_body(world))
    response = client.post(
        f"/v1/cases/{case_id}/consent",
        headers=bearer(analyst_key),
        data={"given_on": "2026-12-01", "scopes": ["court_records"]},
        files={"document": ("consent.pdf", b"<html>not a pdf</html>", "application/pdf")},
    )
    assert response.status_code == 422
    assert "not application/pdf" in response.json()["error"]
    response = client.post(
        f"/v1/cases/{case_id}/consent",
        headers=bearer(analyst_key),
        data={"given_on": "2026-12-01", "scopes": ["everything"]},
    )
    assert response.status_code == 422


def test_screening_is_rate_limited_per_user(
    client: TestClient, analyst_key: str, world: World
) -> None:
    case_id = create(client, analyst_key, case_body(world))
    consent(client, analyst_key, case_id)
    statuses = [
        client.post(f"/v1/cases/{case_id}/screenings", headers=bearer(analyst_key)).status_code
        for _ in range(4)
    ]
    assert statuses == [201, 201, 201, 429]


def test_only_supervisors_verify_the_audit_log(
    client: TestClient, analyst_key: str, supervisor_key: str
) -> None:
    assert client.get("/v1/audit/verification", headers=bearer(analyst_key)).status_code == 403
    result = client.get("/v1/audit/verification", headers=bearer(supervisor_key)).json()
    assert result["intact"] is True
    assert result["entries"] > 0
