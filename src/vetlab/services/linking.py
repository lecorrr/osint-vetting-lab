"""The second hop: organisations a register links the candidate to, and their co-owners.

A candidate rarely appears on a sanctions list in person. The risk this finds is a company
they own or run whose other owner is sanctioned or registered in a hostile state. Every
match found this way hangs off the candidate's own match, so rejecting that one makes the
whole branch moot.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session

from vetlab.core.claims import Affiliation, hostile_state_links
from vetlab.core.countries import country_code, country_in
from vetlab.core.matching import match_org, match_person
from vetlab.core.model import (
    Band,
    ClaimRole,
    MatchAssessment,
    OrgRecord,
    PersonName,
    PersonQuery,
    PersonRecord,
)
from vetlab.core.orgs import looks_like_org, org_key
from vetlab.core.translit import skeleton
from vetlab.db import registry
from vetlab.db.registry import SanctionsRow, SnapshotInfo
from vetlab.db.tables import Match
from vetlab.services.recording import Recorder

SANCTIONS = "opensanctions"


def is_someone_else(query: PersonQuery, name: str) -> bool:
    """Whether a register entry names someone other than the candidate. An entry that even
    resembles the candidate is left to the candidate's own matches, never drawn as a third
    person."""
    return match_person(query, PersonRecord((name,))).band is Band.NONE


def is_organisation(name: str, code: str | None) -> bool:
    """A register code or an organisation's name gives an owner entry away as a company."""
    return bool(code) or looks_like_org(name)


def owner_country(name: str, citizenship: str | None, code: str | None) -> str | None:
    """A country in the entry's own text, as the Ukrainian register adds them, then its
    citizenship; an entry with a Ukrainian register code is Ukrainian."""
    return country_in(name) or country_code(citizenship or "") or ("UA" if code else None)


@dataclass(frozen=True)
class CoOwner:
    name: str
    organisation: bool
    country: str | None
    role: str


@dataclass(frozen=True)
class LinkedOrg:
    parent: Match
    relation: str
    name: str
    other_names: tuple[str, ...]
    identifier: str
    country: str
    co_owners: tuple[CoOwner, ...] = ()

    def affiliation(self) -> Affiliation:
        return Affiliation(
            str(self.parent.id), self.name, self.identifier, self.country, ClaimRole(self.relation)
        )

    def step(self) -> dict[str, str]:
        return {"relation": self.relation, "organisation": self.name, "identifier": self.identifier}


def screen_linked(
    session: Session, recorder: Recorder, snapshot: SnapshotInfo, linked: Sequence[LinkedOrg]
) -> int:
    """Each linked organisation, and each of its co-owners, against sanctions and PEP lists."""
    created = 0
    for org in linked:
        query = OrgRecord((org.name, *org.other_names), countries=frozenset({org.country}))
        created += _screen_org(session, recorder, snapshot, org.parent, query, [org.step()])
        for owner in org.co_owners:
            link = [org.step(), {"relation": "co_owner", "name": owner.name, "role": owner.role}]
            if owner.organisation:
                countries = frozenset({owner.country}) if owner.country else frozenset()
                created += _screen_org(
                    session,
                    recorder,
                    snapshot,
                    org.parent,
                    OrgRecord((owner.name,), countries=countries),
                    link,
                )
            else:
                created += _screen_person(session, recorder, snapshot, org.parent, owner, link)
    return created


def _screen_org(
    session: Session,
    recorder: Recorder,
    snapshot: SnapshotInfo,
    parent: Match,
    query: OrgRecord,
    link: list[dict[str, str]],
) -> int:
    rows = registry.search_sanctions(
        session, snapshot.id, [org_key(n) for n in query.names], person=False
    )
    created = 0
    for row in rows:
        assessment = match_org(
            query, OrgRecord((row.name, *row.aliases), countries=frozenset(row.countries))
        )
        if assessment.band is Band.NONE:
            continue
        _record(
            recorder,
            snapshot,
            row,
            target="organisation",
            parent=parent,
            link=link,
            assessment=assessment,
        )
        created += 1
    return created


def _screen_person(
    session: Session,
    recorder: Recorder,
    snapshot: SnapshotInfo,
    parent: Match,
    owner: CoOwner,
    link: list[dict[str, str]],
) -> int:
    parts = owner.name.split()
    if len(parts) < 2:
        return 0
    query = PersonQuery(
        (PersonName(parts[0], parts[1], parts[2] if len(parts) > 2 else None),),
        None,
        frozenset({owner.country}) if owner.country else frozenset(),
    )
    created = 0
    for row in registry.search_sanctions(session, snapshot.id, [skeleton(owner.name)], person=True):
        assessment = match_person(
            query, PersonRecord((row.name, *row.aliases), row.birth_dates, frozenset(row.countries))
        )
        if assessment.band is Band.NONE:
            continue
        _record(
            recorder,
            snapshot,
            row,
            target="person",
            parent=parent,
            link=link,
            assessment=assessment,
        )
        created += 1
    return created


def _record(
    recorder: Recorder,
    snapshot: SnapshotInfo,
    row: SanctionsRow,
    *,
    target: str,
    parent: Match,
    link: list[dict[str, str]],
    assessment: MatchAssessment,
) -> None:
    evidence = recorder.record_evidence(
        SANCTIONS,
        snapshot,
        f"opensanctions:{row.entity_id}",
        sanctions_record(row),
        "Sanctions or PEP list entry",
    )
    recorder.match(
        source=SANCTIONS,
        target=target,
        record_ref=row.entity_id,
        record=sanctions_record(row),
        assessment=assessment,
        evidence_id=evidence,
        link=link,
        parent=parent,
    )


def sanctions_record(row: SanctionsRow) -> dict[str, object]:
    return {
        "name": row.name,
        "aliases": list(row.aliases),
        "schema": row.schema,
        "kind": row.kind,
        "birth_dates": list(row.birth_dates),
        "countries": list(row.countries),
        "sanctions": list(row.sanctions),
        "programs": list(row.program_ids),
        "datasets": list(row.datasets),
        "last_change": row.last_change,
    }


def hostile_links(
    recorder: Recorder, linked: Sequence[LinkedOrg], hostile_states: frozenset[str]
) -> int:
    """Co-owners registered in, or citizens of, a hostile state."""
    created = 0
    for org in linked:
        owners = [(owner.name, owner.country) for owner in org.co_owners]
        for check in hostile_state_links(org.affiliation(), owners, hostile_states):
            recorder.check(check, match_id=org.parent.id)
            created += 1
    return created
