"""A case's connections, built from what its latest screening recorded, the candidate's
stated history and what the analyst decided.

Nothing is searched again. Companies are expanded from the register documents the
screening kept as evidence, so every link cites the evidence it was read from, and a graph
drawn months later shows what the registers said on the day of the screening.

Only decided matches change what the graph says about anyone. A rejected match leaves
nothing behind; an undecided one leaves its links marked as undecided and flags nobody; a
listing flags a person or company only once the analyst has confirmed it. A register entry
that merely resembles the candidate is left to the candidate's own matches, never drawn as
a second person.
"""

import json
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from vetlab import __version__
from vetlab.blobs import BlobStore, EvidenceIntegrityError
from vetlab.core.claims import WEBSITE_CODES, claim_identifier
from vetlab.core.countries import country_code
from vetlab.core.graph import (
    CANDIDATE,
    Basis,
    Flag,
    Graph,
    Link,
    LinkStatus,
    NodeKind,
    Relation,
)
from vetlab.core.identifiers import normalize_edrpou
from vetlab.core.model import PersonQuery
from vetlab.core.orgs import org_key
from vetlab.core.risk import Policy
from vetlab.core.translit import skeleton_tokens
from vetlab.db.tables import Check, Claim, Evidence, Hit, Match, Subject
from vetlab.errors import InvalidInputError, SourceError
from vetlab.exports import FORMATS, Header
from vetlab.services import audit
from vetlab.services.cases import latest_screening, visible_case
from vetlab.services.linking import is_organisation, is_someone_else, owner_country
from vetlab.services.screening import person_query
from vetlab.services.users import Actor
from vetlab.services.verification import (
    COMPANY_OFFICERS,
    COMPANY_PROFILE,
    COMPANY_RECORD,
    core_claim,
    edr_role,
)
from vetlab.sources.companies_house import claim_role, parse_officers, parse_profile


@dataclass(frozen=True)
class CaseGraph:
    reference: str
    screened_at: datetime | None  # None before the first screening: claims only
    graph: Graph


@dataclass(frozen=True)
class ExportedGraph:
    reference: str
    suffix: str  # gexf, graphml, maltego.zip
    media_type: str
    body: bytes

    @property
    def file_name(self) -> str:
        return f"{self.reference}-connections.{self.suffix}"


def export_graph(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    policy: Policy,
    blobs: BlobStore,
    *,
    fmt: str,
    now: datetime,
) -> ExportedGraph:
    """The graph as a file for another tool. The export is audited: the file leaves the
    system's controls, so the log says who took which case's connections, and when."""
    chosen = FORMATS.get(fmt)
    if chosen is None:
        raise InvalidInputError(f"export format must be one of {', '.join(FORMATS)}")
    built = case_graph(session, actor, case_id, policy, blobs)
    header = Header(built.reference, built.screened_at, now, f"osint-vetting-lab {__version__}")
    body = chosen.write(built.graph, header)
    audit.append(
        session,
        actor_id=actor.id,
        action="graph.exported",
        case_id=case_id,
        details={"format": fmt, "nodes": len(built.graph.nodes), "edges": len(built.graph.edges)},
        now=now,
    )
    return ExportedGraph(built.reference, chosen.suffix, chosen.media_type, body)


def case_graph(
    session: Session, actor: Actor, case_id: uuid.UUID, policy: Policy, blobs: BlobStore
) -> CaseGraph:
    case = visible_case(session, actor, case_id)
    subject = session.get_one(Subject, case.id)
    builder = _Builder(session, blobs, person_query(subject))
    builder.candidate(subject)
    screening = latest_screening(session, case.id)
    checks: Sequence[Check] = ()
    if screening is not None:
        matches = session.scalars(
            select(Match)
            .where(Match.screening_id == screening.id, Match.status != "rejected")
            .order_by(Match.parent_id.nulls_first(), Match.source, Match.record_ref)
        ).all()
        for match in matches:
            if match.parent_id is None:
                builder.from_match(match)
            elif match.status == "confirmed":
                builder.from_listing(match)
        checks = session.scalars(
            select(Check).where(Check.screening_id == screening.id).order_by(Check.id)
        ).all()
    claims = session.scalars(
        select(Claim).where(Claim.case_id == case.id).order_by(Claim.start_date, Claim.id)
    ).all()
    builder.from_claims(claims, checks)
    builder.undeclared(checks)
    builder.from_hits(
        session.scalars(
            select(Hit).where(Hit.case_id == case.id, Hit.status == "relevant").order_by(Hit.id)
        )
    )
    builder.graph.flag_countries(policy.hostile_states, Flag.HOSTILE_STATE)
    return CaseGraph(case.reference, screening.finished_at if screening else None, builder.graph)


class _Builder:
    def __init__(self, session: Session, blobs: BlobStore, query: PersonQuery) -> None:
        self.session = session
        self.blobs = blobs
        self.query = query
        self.graph = Graph()
        self._expanded: set[tuple[str, uuid.UUID]] = set()

    def candidate(self, subject: Subject) -> None:
        name = f"{subject.given_name} {subject.surname}"
        country = subject.citizenships[0] if subject.citizenships else None
        self.graph.node(CANDIDATE, NodeKind.PERSON, name, country=country, flags=[Flag.CANDIDATE])

    # The candidate's own matches

    def from_match(self, match: Match) -> None:
        status = LinkStatus.CONFIRMED if match.status == "confirmed" else LinkStatus.UNCONFIRMED
        if match.source == "ua_edr":
            self._edr_role(match, status)
        elif match.source == "gb_companies_house":
            self._appointments(match, status)
        elif match.source == "us_courtlistener":
            self._court_case(match, status)
        elif match.source == "opensanctions" and status is LinkStatus.CONFIRMED:
            self._listed(CANDIDATE, match)

    def _edr_role(self, match: Match, status: LinkStatus) -> None:
        record = match.record
        company = record.get("company") or {}
        code = normalize_edrpou(str(company.get("edrpou") or ""))
        relation = _edr_relation(str(record.get("role")), record.get("position"))
        if code is None or relation is None:
            return
        key = self._edr_company(code, company)
        link = Link(
            relation,
            Basis.REGISTER,
            status,
            share_percent=_percent(record.get("share_percent")),
            evidence=(str(match.evidence_id),),
        )
        self.graph.link(CANDIDATE, key, link)
        self._expand_edr(key, match.evidence_id)

    def _appointments(self, match: Match, status: LinkStatus) -> None:
        for appointment in match.record.get("appointments") or []:
            number = appointment.get("number")
            if not number:
                continue
            key = f"GB-COH:{number}"
            label = str(appointment.get("company") or key)
            self.graph.node(key, NodeKind.ORGANISATION, label, identifier=key, country="GB")
            link = Link(
                _officer_relation(appointment.get("role")),
                Basis.REGISTER,
                status,
                start=appointment.get("appointed_on"),
                end=appointment.get("resigned_on"),
                evidence=(str(match.evidence_id),),
            )
            self.graph.link(CANDIDATE, key, link)

    def _court_case(self, match: Match, status: LinkStatus) -> None:
        record = match.record
        key = f"court:{match.record_ref}"
        self.graph.node(
            key,
            NodeKind.COURT_CASE,
            str(record.get("case_name") or key),
            details=_details(
                court=record.get("court"),
                filed=record.get("date_filed"),
                docket=record.get("docket_number"),
            ),
        )
        if status is LinkStatus.CONFIRMED:  # an undecided case is nobody's risk yet
            self._flag(key, Flag.LITIGATION, match)
        party = Link(
            Relation.PARTY,
            Basis.COURT,
            status,
            start=record.get("date_filed"),
            evidence=(str(match.evidence_id),),
        )
        self.graph.link(CANDIDATE, key, party)
        for reason in match.reasons:
            name = str((reason.get("values") or {}).get("record") or "")
            if reason.get("code") == "known_org_is_party" and name:
                self.graph.link(self._organisation(name, None), key, party)

    # Who is on a list

    def from_listing(self, match: Match) -> None:
        """A confirmed listing found by the second hop: the company the candidate is linked
        to, or one of its other owners."""
        steps = match.link
        company = str(steps[0]["identifier"])
        if company not in self.graph.nodes:
            return  # the candidate's own match it hangs off was rejected since: moot
        if len(steps) == 1:
            self._listed(company, match)
            return
        name = str(steps[1].get("name") or "")
        owner = self._owner(name, None, None)
        if owner is None:
            return
        if self.graph.edge(owner, company) is None:
            beneficiary = steps[1].get("role") == "beneficiary"
            relation = Relation.BENEFICIAL_OWNER if beneficiary else Relation.FOUNDER
            link = Link(
                relation, Basis.REGISTER, LinkStatus.CONFIRMED, evidence=(str(match.evidence_id),)
            )
            self.graph.link(owner, company, link)
        self._listed(owner, match)

    def _listed(self, key: str, match: Match) -> None:
        node = self.graph.nodes[key]
        self._flag(key, Flag.PEP if match.record.get("kind") == "pep" else Flag.SANCTIONED, match)
        name = str(match.record.get("name") or "")
        if name and name != node.label:
            node.details["listed_as"] = name
        lists = ", ".join(str(item) for item in match.record.get("datasets") or [])
        if lists:
            node.details["lists"] = lists

    def _flag(self, key: str, flag: Flag, match: Match) -> None:
        node = self.graph.nodes[key]
        node.flags.add(flag)
        if str(match.evidence_id) not in node.evidence:
            node.evidence.append(str(match.evidence_id))

    # The stated history

    def from_claims(self, claims: Sequence[Claim], checks: Sequence[Check]) -> None:
        by_claim: dict[uuid.UUID, list[Check]] = defaultdict(list)
        for check in checks:
            if check.claim_id is not None:
                by_claim[check.claim_id].append(check)
        ids = {check.evidence_id for check in checks if check.evidence_id is not None}
        kinds = {
            row.id: row.description
            for row in self.session.scalars(select(Evidence).where(Evidence.id.in_(ids)))
        }
        for claim in claims:
            found = by_claim.get(claim.id, [])
            evidence = sorted({check.evidence_id for check in found if check.evidence_id}, key=str)
            records = [item for item in evidence if kinds.get(item) == COMPANY_RECORD]
            key = self._claimed_org(claim, records)
            link = Link(
                Relation(claim.role),
                Basis.CLAIM,
                _claim_status(found),
                start=claim.start_date.isoformat(),
                end=claim.end_date.isoformat() if claim.end_date else None,
                evidence=tuple(str(item) for item in evidence),
            )
            self.graph.link(CANDIDATE, key, link)
            for item in evidence:
                if kinds.get(item) == COMPANY_RECORD:
                    self._expand_edr(key, item)
                elif kinds.get(item) == COMPANY_OFFICERS:
                    self._expand_officers(key, item)
                elif kinds.get(item) == COMPANY_PROFILE:
                    self._profile(key, item)

    def _claimed_org(self, claim: Claim, records: Sequence[uuid.UUID]) -> str:
        """The organisation a claim names: the company the register check found, else the
        number the candidate gave, else the name."""
        for item in records:
            record = self._record(item)
            code = normalize_edrpou(str(record.get("edrpou") or ""))
            if code is not None:
                return self._edr_company(code, record)
        return self._organisation(
            claim.organisation, claim.country, claim_identifier(core_claim(claim))
        )

    def undeclared(self, checks: Iterable[Check]) -> None:
        for check in checks:
            key = str(check.details.get("identifier") or "")
            if check.code == "undisclosed_affiliation" and key in self.graph.nodes:
                self.graph.nodes[key].details["undeclared"] = "yes"

    # Mentions

    def from_hits(self, hits: Iterable[Hit]) -> None:
        for hit in hits:
            if hit.target == "person":
                self.graph.nodes[CANDIDATE].mentions += 1
            elif (key := self._find_org(hit.matched)) is not None:
                self.graph.nodes[key].mentions += 1

    # Companies, from the documents the screening kept

    def _edr_company(self, code: str, company: Mapping[str, Any]) -> str:
        key = f"UA-EDR:{code}"
        self.graph.node(
            key,
            NodeKind.ORGANISATION,
            str(company.get("short_name") or company.get("name") or key),
            identifier=key,
            country="UA",
            details=_details(registered=company.get("registered_on"), status=company.get("status")),
        )
        return key

    def _expand_edr(self, company: str, evidence_id: uuid.UUID) -> None:
        if (company, evidence_id) in self._expanded:
            return
        self._expanded.add((company, evidence_id))
        for role in self._record(evidence_id).get("roles") or []:
            relation = _edr_relation(str(role.get("kind")), role.get("position"))
            party = self._owner(
                str(role.get("name") or ""), role.get("code"), role.get("citizenship")
            )
            if relation is None or party is None:
                continue
            link = Link(
                relation,
                Basis.REGISTER,
                LinkStatus.CONFIRMED,
                share_percent=_percent(role.get("share_percent")),
                evidence=(str(evidence_id),),
            )
            self.graph.link(party, company, link)

    def _expand_officers(self, company: str, evidence_id: uuid.UUID) -> None:
        if (company, evidence_id) in self._expanded:
            return
        self._expanded.add((company, evidence_id))
        try:
            officers = parse_officers(self._body(evidence_id))
        except SourceError as error:
            raise EvidenceIntegrityError(
                f"evidence {evidence_id} is not an officer list"
            ) from error
        for officer in officers:
            name = _officer_name(officer.name)
            if not is_someone_else(self.query, name):
                continue
            key = _person_key(name)
            country = country_code(officer.nationality or "")
            self.graph.node(key, NodeKind.PERSON, name, country=country)
            link = Link(
                _officer_relation(officer.role),
                Basis.REGISTER,
                LinkStatus.CONFIRMED,
                start=officer.appointed_on.isoformat() if officer.appointed_on else None,
                end=officer.resigned_on.isoformat() if officer.resigned_on else None,
                evidence=(str(evidence_id),),
            )
            self.graph.link(key, company, link)

    def _profile(self, company: str, evidence_id: uuid.UUID) -> None:
        try:
            profile = parse_profile(self._body(evidence_id))
        except SourceError as error:
            raise EvidenceIntegrityError(
                f"evidence {evidence_id} is not a company profile"
            ) from error
        details = _details(
            registered=profile.created_on.isoformat() if profile.created_on else None,
            dissolved=profile.ceased_on.isoformat() if profile.ceased_on else None,
            status=profile.status,
        )
        for name, value in details.items():
            self.graph.nodes[company].details.setdefault(name, value)

    def _owner(self, name: str, code: object, citizenship: object) -> str | None:
        """The node for someone a register names, or None for the candidate."""
        if not name.strip():
            return None
        code_text = str(code) if code else None
        country = owner_country(name, str(citizenship) if citizenship else None, code_text)
        if is_organisation(name, code_text):
            edrpou = normalize_edrpou(code_text or "")
            return self._organisation(name, country, f"UA-EDR:{edrpou}" if edrpou else None)
        if not is_someone_else(self.query, name):
            return None
        key = _person_key(name)
        self.graph.node(key, NodeKind.PERSON, _display(name), country=country)
        return key

    def _organisation(self, name: str, country: str | None, identifier: str | None = None) -> str:
        key = identifier or self._find_org(name) or f"org:{org_key(name) or name.strip()}"
        self.graph.node(
            key, NodeKind.ORGANISATION, name.strip(), identifier=identifier, country=country
        )
        return key

    def _find_org(self, name: str) -> str | None:
        """An organisation already in the graph under the same name, legal form, quotes and
        script aside. Nothing looser: a wrong merge would invent a connection."""
        wanted = org_key(name)
        if not wanted:
            return None
        for key, node in sorted(self.graph.nodes.items()):
            if node.kind is NodeKind.ORGANISATION and org_key(node.label) == wanted:
                return key
        return None

    def _record(self, evidence_id: uuid.UUID) -> Mapping[str, Any]:
        """The register record a "Company record" document holds."""
        try:
            document = json.loads(self._body(evidence_id))
            record = document["record"]
        except (ValueError, KeyError, TypeError) as error:
            raise EvidenceIntegrityError(
                f"evidence {evidence_id} is not a register record"
            ) from error
        if not isinstance(record, dict):
            raise EvidenceIntegrityError(f"evidence {evidence_id} is not a register record")
        return record

    def _body(self, evidence_id: uuid.UUID) -> bytes:
        return self.blobs.get(self.session.get_one(Evidence, evidence_id).sha256)


def _claim_status(checks: Sequence[Check]) -> LinkStatus:
    """What the registers say about a stated role. A website check is about the employer's
    domain, not the role, so it neither confirms nor contradicts the link."""
    checks = [check for check in checks if check.code not in WEBSITE_CODES]
    if any(check.outcome == "discrepancy" for check in checks):
        return LinkStatus.CONTRADICTED
    if any(check.code == "role_on_register" and check.outcome == "confirmed" for check in checks):
        return LinkStatus.CONFIRMED
    return LinkStatus.UNVERIFIED


def _edr_relation(kind: str, position: object) -> Relation | None:
    """What a Ukrainian register entry makes someone: the claim roles first, so the head
    is a director here as in verification; other signers may sign without running it."""
    role = edr_role(kind, str(position) if position is not None else None)
    if role is not None:
        return Relation(role.value)
    return Relation.SIGNATORY if kind == "signer" else None


def _officer_relation(role: object) -> Relation:
    text = str(role or "")
    if claim_role(text) is not None:
        return Relation.DIRECTOR
    return Relation.SECRETARY if "secretary" in text else Relation.OFFICER


def _officer_name(name: str) -> str:
    """Companies House writes "HALE, Jonathan Peter"; the graph shows "Jonathan Peter Hale"."""
    surname, comma, given = name.partition(",")
    return _display(f"{given} {surname}" if comma else name)


def _display(name: str) -> str:
    """Registers write names, or surnames, in capitals; a diagram reads better without."""
    return " ".join(
        word.title() if word.isupper() and len(word) > 1 else word for word in name.split()
    )


def _person_key(name: str) -> str:
    """People with no identifier are known by their name, its parts in any order."""
    return "person:" + " ".join(sorted(skeleton_tokens(name)))


def _percent(value: object) -> float | None:
    return None if value is None or value == "" else float(str(value))


def _details(**values: object) -> dict[str, str]:
    return {name: str(value) for name, value in values.items() if value not in (None, "")}
