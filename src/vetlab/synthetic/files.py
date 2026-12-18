"""The fictional world written in each real source's own format.

These writers do not share code with the parsers in `vetlab.sources`: the parsers are
tested against files produced independently, from the published formats, the way the real
files will reach them.
"""

import csv
import io
import zipfile
from datetime import date
from xml.sax.saxutils import escape

from vetlab.synthetic.world import CourtCase, UkCompany, UkOfficer, World

OPENSANCTIONS_COLUMNS = (
    "id",
    "schema",
    "name",
    "aliases",
    "birth_date",
    "countries",
    "addresses",
    "identifiers",
    "sanctions",
    "phones",
    "emails",
    "program_ids",
    "dataset",
    "first_seen",
    "last_seen",
    "last_change",
)
EDR_XML_NAME = "17.1-EX_XML_EDR_UO_FULL_SYNTHETIC.xml"


def opensanctions_csv(world: World) -> bytes:
    """targets.simple.csv: multi-valued cells are themselves semicolon-separated CSV."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(OPENSANCTIONS_COLUMNS)
    for entry in world.sanctions:
        writer.writerow(
            [
                entry.entity_id,
                entry.schema,
                entry.name,
                _nested(entry.aliases),
                entry.birth_date,
                _nested(entry.countries),
                "",
                _nested(entry.identifiers),
                _nested(entry.sanctions),
                "",
                "",
                _nested(entry.program_ids),
                _nested(entry.datasets),
                "2025-01-15T00:00:00",
                "2026-12-16T06:00:00",
                "2026-11-02T06:00:00",
            ]
        )
    return buffer.getvalue().encode("utf-8")


def _nested(values: tuple[str, ...]) -> str:
    if not values:
        return ""
    buffer = io.StringIO(newline="")
    csv.writer(buffer, delimiter=";", lineterminator="").writerow(values)
    return buffer.getvalue()


def edr_zip(world: World) -> bytes:
    """UO.zip: one windows-1251 XML file of SUBJECT records."""
    lines = ['<?xml version="1.0" encoding="windows-1251"?>', "<DATA>"]
    for company in world.edr:
        lines.append("<SUBJECT>")
        lines.append(_element("NAME", company.name))
        lines.append(_element("SHORT_NAME", company.short_name))
        lines.append(_element("EDRPOU", company.edrpou))
        lines.append(_element("OPF", company.legal_form))
        lines.append(_element("STAN", company.status))
        lines.append(_element("AUTHORIZED_CAPITAL", company.capital_uah))
        lines.append(_element("REGISTRATION", f"Дата: {company.registered_on:%d.%m.%Y}"))
        for group, tag, values in (
            ("FOUNDERS", "FOUNDER", company.founders),
            ("BENEFICIARIES", "BENEFICIARY", company.beneficiaries),
            ("SIGNERS", "SIGNER", company.signers),
            ("MEMBERS", "MEMBER", company.members),
        ):
            lines.append(
                f"<{group}>" + "".join(_element(tag, value) for value in values) + f"</{group}>"
            )
        lines.append("</SUBJECT>")
    lines.append("</DATA>")
    xml = "\n".join(lines).encode("cp1251")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(EDR_XML_NAME, xml)
    return archive.getvalue()


def _element(tag: str, text: str) -> str:
    return f"<{tag}>{escape(text)}</{tag}>"


def officer_search(world: World, query: str, limit: int) -> dict[str, object]:
    """Companies House /search/officers: any query word matching a word of the name."""
    words = {word for word in _words(query) if len(word) >= 3}
    seen: dict[str, tuple[UkOfficer, int]] = {}
    for company in world.uk_companies:
        for officer in company.officers:
            if words & set(_words(officer.name)):
                previous = seen.get(officer.officer_id)
                seen[officer.officer_id] = (officer, (previous[1] if previous else 0) + 1)
    items = [
        {
            "title": _display_name(officer.name),
            "kind": "searchresults#officer",
            "description": f"Total number of appointments {count}",
            "description_identifiers": ["appointment-count", "born-on"],
            "date_of_birth": _birth(officer),
            "appointment_count": count,
            "address_snippet": "1 Example Street, London, EC1A 1AA",
            "links": {"self": f"/officers/{officer.officer_id}/appointments"},
            "snippet": "",
            "matches": {"title": [1, 4], "snippet": []},
        }
        for officer, count in list(seen.values())[:limit]
    ]
    return {
        "kind": "search#officers",
        "start_index": 0,
        "items_per_page": limit,
        "total_results": len(seen),
        "items": items,
    }


def appointments(world: World, officer_id: str) -> dict[str, object] | None:
    found = [
        (company, officer)
        for company in world.uk_companies
        for officer in company.officers
        if officer.officer_id == officer_id
    ]
    if not found:
        return None
    first = found[0][1]
    return {
        "kind": "personal-appointment",
        "name": _display_name(first.name),
        "date_of_birth": _birth(first),
        "is_corporate_officer": False,
        "total_results": len(found),
        "items_per_page": 35,
        "start_index": 0,
        "links": {"self": f"/officers/{officer_id}/appointments"},
        "items": [
            {
                "appointed_to": {
                    "company_name": company.name,
                    "company_number": company.number,
                    "company_status": company.status,
                },
                "name": _display_name(officer.name),
                "officer_role": officer.role,
                "appointed_on": officer.appointed_on.isoformat(),
                "resigned_on": _iso(officer.resigned_on),
                "nationality": officer.nationality,
                "links": {"company": f"/company/{company.number}"},
            }
            for company, officer in found
        ],
    }


def company_profile(world: World, number: str) -> dict[str, object] | None:
    company = _company(world, number)
    if company is None:
        return None
    return {
        "company_name": company.name,
        "company_number": company.number,
        "company_status": company.status,
        "type": "ltd",
        "jurisdiction": "england-wales",
        "date_of_creation": company.created_on.isoformat(),
        "date_of_cessation": _iso(company.ceased_on),
        "registered_office_address": {"address_line_1": "1 Example Street", "locality": "London"},
        "links": {"self": f"/company/{company.number}"},
    }


def company_officers(world: World, number: str) -> dict[str, object] | None:
    company = _company(world, number)
    if company is None:
        return None
    return {
        "kind": "officer-list",
        "active_count": sum(1 for officer in company.officers if officer.resigned_on is None),
        "resigned_count": sum(1 for officer in company.officers if officer.resigned_on),
        "total_results": len(company.officers),
        "items_per_page": 35,
        "start_index": 0,
        "items": [
            {
                "name": officer.name,
                "officer_role": officer.role,
                "appointed_on": officer.appointed_on.isoformat(),
                "resigned_on": _iso(officer.resigned_on),
                "date_of_birth": _birth(officer),
                "nationality": officer.nationality,
                "links": {
                    "officer": {"appointments": f"/officers/{officer.officer_id}/appointments"}
                },
            }
            for officer in company.officers
        ],
    }


def case_search(world: World, query: str) -> dict[str, object]:
    """CourtListener /api/rest/v4/search/ for a caseName:("phrase") query."""
    phrase = query.split('"')[1].casefold() if query.count('"') >= 2 else query.casefold()
    hits: list[CourtCase] = [
        case for case in world.court_cases if phrase and phrase in case.case_name.casefold()
    ]
    return {
        "count": len(hits),
        "next": None,
        "previous": None,
        "results": [
            {
                "absolute_url": f"/opinion/{case.cluster_id}/{_slug(case.case_name)}/",
                "caseName": case.case_name,
                "court": case.court,
                "court_id": case.court_id,
                "dateFiled": case.date_filed.isoformat(),
                "docketNumber": case.docket_number,
                "cluster_id": case.cluster_id,
                "docket_id": case.cluster_id + 1,
                "judge": "",
                "opinions": [
                    {
                        "download_url": None,
                        "local_path": None,
                        "snippet": "Synthetic opinion text.",
                        "type": "lead-opinion",
                    }
                ],
            }
            for case in hits
        ],
    }


def _company(world: World, number: str) -> UkCompany | None:
    return next((company for company in world.uk_companies if company.number == number), None)


def _words(text: str) -> list[str]:
    return "".join(char if char.isalnum() else " " for char in text.casefold()).split()


def _display_name(name: str) -> str:
    """ "SURNAME, Forenames" as a search result title: "Forenames SURNAME"."""
    surname, _, forenames = name.partition(", ")
    return f"{forenames} {surname}".strip()


def _birth(officer: UkOfficer) -> dict[str, int] | None:
    if officer.birth_year is None:
        return None
    return {"month": officer.birth_month or 1, "year": officer.birth_year}


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _slug(text: str) -> str:
    return "-".join(_words(text))
