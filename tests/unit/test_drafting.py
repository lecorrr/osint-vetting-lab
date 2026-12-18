import httpx
import pytest

from vetlab.errors import SourceError
from vetlab.services import drafting
from vetlab.sources.download import download


def test_a_pep_listing_reads_as_a_pep() -> None:
    draft = drafting.direct_listing({"name": "A B", "kind": "pep", "datasets": ["ds_peps"]})
    assert draft.title_en == "Match with a list of politically exposed persons"
    assert "ds_peps" in draft.statement_uk


def test_a_linked_company_that_is_itself_listed() -> None:
    draft = drafting.linked_listing(
        {"name": "X LLC", "datasets": ["ds"]},
        [{"relation": "director", "organisation": "X", "identifier": "GB-COH:ZZ000001"}],
    )
    assert "the company itself matches" in draft.statement_en
    assert "є керівником X" in draft.statement_uk


@pytest.mark.parametrize(
    ("code", "values", "english"),
    [
        ("organisation_not_found", {"number": "123"}, "is not in the register"),
        (
            "ended_after_dissolution",
            {"claimed_end": "2024-01-01", "dissolved_on": "2023-05-02"},
            "dissolved on 2023-05-02",
        ),
        ("role_period_differs", {"appointed_on": "2020-09-01"}, "(2020-09-01 - ...)"),
        (
            "hostile_state_link",
            {"organisation": "X", "co_owner": "Y", "country": "BY"},
            "registered in Belarus: Y",
        ),
    ],
)
def test_discrepancies_have_wording_in_both_languages(
    code: str, values: dict[str, str], english: str
) -> None:
    draft = drafting.discrepancy(code, values, "Org", declared_no_interests=False)
    assert draft is not None
    assert english in draft.statement_en
    assert draft.statement_uk
    assert drafting.discrepancy("role_on_register", values, "Org", False) is None


def test_a_download_is_hashed_and_bounded(tmp_path: pytest.TempPathFactory) -> None:
    from pathlib import Path

    folder = Path(str(tmp_path))
    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b"x" * 10))
    )
    done = download(client, "https://files.test/data/UO.zip", folder, source="t", max_bytes=10)
    assert (done.path.name, done.size_bytes) == ("UO.zip", 10)
    with pytest.raises(SourceError, match="larger than"):
        download(client, "https://files.test/big.zip", folder, source="t", max_bytes=5)
    missing = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(404)))
    with pytest.raises(SourceError, match="HTTP 404"):
        download(missing, "https://files.test/none.zip", folder, source="t", max_bytes=5)

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    broken = httpx.Client(transport=httpx.MockTransport(refuse))
    with pytest.raises(SourceError, match="could not download"):
        download(broken, "https://files.test/x.zip", folder, source="t", max_bytes=5)
    assert sorted(p.name for p in folder.iterdir()) == ["UO.zip"]  # no partial files left
