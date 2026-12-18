"""Images over HTTP: upload, download, list, decide."""

from collections.abc import Iterator
from dataclasses import replace

import pytest
from starlette.testclient import TestClient

from tests.integration.conftest import make_user
from tests.integration.helpers import now
from tests.integration.test_api import bearer, case_body
from tests.pictures import jpeg
from vetlab.api.app import create_app
from vetlab.api.limits import MAX_BODY_BYTES
from vetlab.services.users import Role
from vetlab.settings import Settings
from vetlab.sources.images import ImageDownloader
from vetlab.sources.netguard import UrlGuard, loopback
from vetlab.synthetic import images as synthetic
from vetlab.synthetic.server import RunningServer
from vetlab.synthetic.world import World
from vetlab.wiring import Wiring

pytestmark = pytest.mark.usefixtures("imported")
SCOPES = ["company_registers", "image_analysis"]


@pytest.fixture(scope="module")
def client(settings: Settings) -> Iterator[TestClient]:
    limited = settings.model_copy(update={"screening_per_minute": 8})
    with TestClient(create_app(limited)) as test_client:
        yield test_client


def opened(client: TestClient, world: World, headers: dict[str, str]) -> str:
    case_id = str(client.post("/v1/cases", json=case_body(world), headers=headers).json()["id"])
    consent = client.post(
        f"/v1/cases/{case_id}/consent",
        data={"given_on": now().date().isoformat(), "scopes": SCOPES},
        headers=headers,
    )
    assert consent.status_code == 204, consent.text
    return case_id


def upload(
    client: TestClient,
    case_id: str,
    headers: dict[str, str],
    data: bytes,
    name: str = "letter.jpg",
    **form: str,
) -> object:
    fields = {"provenance": "submitted", "depicts": "document", "note": "Reference letter"}
    return client.post(
        f"/v1/cases/{case_id}/images",
        files={"file": (name, data, "image/jpeg")},
        data=fields | form,
        headers=headers,
    )


def test_an_uploaded_letter_is_inspected_listed_and_decided(
    client: TestClient, wiring: Wiring, world: World
) -> None:
    headers = bearer(make_user(wiring, Role.ANALYST)[1])
    case_id = opened(client, world, headers)
    sent = upload(client, case_id, headers, synthetic.image("letter", now()).data)
    assert sent.status_code == 201, sent.text  # type: ignore[attr-defined]
    image = sent.json()  # type: ignore[attr-defined]
    assert image["status"] == "pending"
    assert image["file_name"] == "letter.jpg"
    assert {"editing_software", "thumbnail_differs"} <= {s["code"] for s in image["signals"]}
    assert image["reverse_search"] == []
    assert image["reverse_search_withheld"] == "not_public"
    preview = client.get(f"/v1/cases/{case_id}/evidence/{image['preview_id']}", headers=headers)
    assert preview.status_code == 200
    listed = client.get(f"/v1/cases/{case_id}/images?status=pending", headers=headers).json()
    assert [i["id"] for i in listed] == [image["id"]]
    decided = client.post(
        f"/v1/cases/{case_id}/images/{image['id']}/decision",
        json={"relevant": True, "reason": "Edited after it was photographed."},
        headers=headers,
    )
    assert decided.json()["status"] == "relevant"
    assert client.get(f"/v1/cases/{case_id}/images?status=pending", headers=headers).json() == []


@pytest.mark.parametrize(
    ("data", "form", "detail"),
    [
        (b"%PDF-1.7 not an image", {}, "not an image"),
        (jpeg()[:2000], {}, "could not be decoded"),
        (jpeg(), {"provenance": "found_online"}, "needs the address"),
        (jpeg(), {"depicts": "face"}, "depicts"),
    ],
    ids=["pdf", "truncated", "no-address", "bad-depicts"],
)
def test_uploads_that_cannot_be_used_are_refused(
    client: TestClient,
    wiring: Wiring,
    world: World,
    data: bytes,
    form: dict[str, str],
    detail: str,
) -> None:
    headers = bearer(make_user(wiring, Role.ANALYST)[1])
    case_id = opened(client, world, headers)
    refused = upload(client, case_id, headers, data, **form)
    assert refused.status_code == 422  # type: ignore[attr-defined]
    assert detail in refused.text  # type: ignore[attr-defined]


def test_an_upload_over_the_size_limit_is_refused(
    client: TestClient, wiring: Wiring, world: World
) -> None:
    headers = bearer(make_user(wiring, Role.ANALYST)[1])
    case_id = opened(client, world, headers)
    refused = upload(client, case_id, headers, b"\xff\xd8\xff" + b"\x00" * (20 * 1024 * 1024))
    assert refused.status_code == 422  # type: ignore[attr-defined]
    assert "20 MB or less" in refused.text  # type: ignore[attr-defined]


def test_bodies_over_the_ceiling_are_refused_before_a_route_reads_them(
    client: TestClient, wiring: Wiring, world: World
) -> None:
    headers = bearer(make_user(wiring, Role.ANALYST)[1])
    case_id = opened(client, world, headers)
    declared = upload(client, case_id, headers, b"\x00" * (MAX_BODY_BYTES + 1))
    assert declared.status_code == 413  # type: ignore[attr-defined]
    assert "larger than" in declared.text  # type: ignore[attr-defined]

    def unannounced() -> Iterator[bytes]:
        for _ in range(MAX_BODY_BYTES // (1024 * 1024) + 2):
            yield b"\x00" * (1024 * 1024)

    streamed = client.post(
        f"/v1/cases/{case_id}/images",
        content=unannounced(),
        headers=headers | {"Content-Type": "multipart/form-data; boundary=x"},
    )
    assert streamed.status_code in (400, 413)
    assert client.get(f"/v1/cases/{case_id}/images", headers=headers).json() == []


def test_an_image_on_a_public_page_is_downloaded_with_reverse_search_links(
    client: TestClient, wiring: Wiring, world: World, server: RunningServer
) -> None:
    headers = bearer(make_user(wiring, Role.ANALYST)[1])
    case_id = opened(client, world, headers)
    url = server.page("kyiv-ledger.example", "/media/borei-warehouse.jpg")
    body = {"url": url, "depicts": "place", "note": "Warehouse photo in an article"}
    # The server's own downloader opens public addresses only; the fictional site is not one.
    refused = client.post(f"/v1/cases/{case_id}/images/download", json=body, headers=headers)
    assert refused.status_code == 422
    app_wiring: Wiring = client.app.state.wiring  # type: ignore[attr-defined]
    guard = UrlGuard(rule=loopback, resolver=lambda host, port: ["127.0.0.1"], ports=None)
    client.app.state.wiring = replace(  # type: ignore[attr-defined]
        app_wiring, images=replace(app_wiring.images, downloader=ImageDownloader(guard))
    )
    try:
        saved = client.post(f"/v1/cases/{case_id}/images/download", json=body, headers=headers)
    finally:
        client.app.state.wiring = app_wiring  # type: ignore[attr-defined]
    assert saved.status_code == 201, saved.text
    image = saved.json()
    assert (image["provenance"], image["file_name"]) == ("found_online", "borei-warehouse.jpg")
    assert [link["engine"] for link in image["reverse_search"]] == [
        "Google Lens",
        "Bing Visual Search",
        "TinEye",
    ]
    assert "hostile_state_location" in {s["code"] for s in image["signals"]}


def test_other_analysts_cannot_reach_a_case_s_images(
    client: TestClient, wiring: Wiring, world: World
) -> None:
    owner = bearer(make_user(wiring, Role.ANALYST)[1])
    stranger = bearer(make_user(wiring, Role.ANALYST)[1])
    case_id = opened(client, world, owner)
    image_id = upload(client, case_id, owner, jpeg()).json()["id"]  # type: ignore[attr-defined]
    assert upload(client, case_id, stranger, jpeg(), "b.jpg").status_code == 404  # type: ignore[attr-defined]
    decision = {"relevant": False, "reason": "x" * 12}
    download = {"url": "https://a.example/a.jpg", "depicts": "place", "note": "abc"}
    for method, path, body in (
        ("GET", f"/v1/cases/{case_id}/images", None),
        ("POST", f"/v1/cases/{case_id}/images/{image_id}/decision", decision),
        ("POST", f"/v1/cases/{case_id}/images/download", download),
    ):
        assert client.request(method, path, json=body, headers=stranger).status_code == 404


def test_uploads_are_rate_limited_per_user(
    client: TestClient, wiring: Wiring, world: World
) -> None:
    headers = bearer(make_user(wiring, Role.ANALYST)[1])
    case_id = opened(client, world, headers)
    codes = [
        upload(client, case_id, headers, b"not an image", f"{n}.jpg").status_code  # type: ignore[attr-defined]
        for n in range(9)
    ]
    assert codes == [422] * 8 + [429]
