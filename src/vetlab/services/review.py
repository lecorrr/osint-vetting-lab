"""The analyst's part: deciding matches, and writing the graded findings the report rests on.

Every decision needs a written reason, and the reasons for rejecting a match appear in the
report next to the reasons for confirming one: a false positive that was ruled out, and
why, is part of a defensible vetting. Findings carry an Admiralty grade and a likelihood
and impact, from which the policy's matrix gives each its risk level.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from vetlab.core.claims import CHECK_CATEGORY, WEBSITE_CODES, CheckCode
from vetlab.core.grading import Credibility, Grade, suggest_credibility
from vetlab.core.images import WARNINGS, SignalCode
from vetlab.core.model import Band
from vetlab.core.risk import SCALE, Policy
from vetlab.db.tables import (
    Capture,
    Check,
    Claim,
    Evidence,
    Finding,
    FindingEvidence,
    Hit,
    Image,
    Match,
    Subject,
)
from vetlab.errors import ConflictError, InvalidInputError, NotFoundError
from vetlab.services import audit, drafting
from vetlab.services.cases import editable_case, latest_screening, visible_case
from vetlab.services.users import Actor

MIN_REASON = 10
_CLAIM_SOURCES = {"UA": "ua_edr", "GB": "gb_companies_house"}
IMAGE_SOURCE = "images"
_HOSTILE_IMAGE = frozenset({SignalCode.HOSTILE_STATE_LOCATION, SignalCode.NEAR_HOSTILE_STATE})


@dataclass(frozen=True)
class FindingInput:
    category: str
    title_uk: str
    title_en: str
    statement_uk: str
    statement_en: str
    grade: Grade
    likelihood: int
    impact: int
    evidence_ids: tuple[uuid.UUID, ...]


def latest_matches(session: Session, actor: Actor, case_id: uuid.UUID) -> list[Match]:
    case = visible_case(session, actor, case_id)
    screening = latest_screening(session, case.id)
    if screening is None:
        return []
    return list(
        session.scalars(
            select(Match)
            .where(Match.screening_id == screening.id)
            .order_by(Match.parent_id.nulls_first(), Match.score.desc())
        )
    )


def latest_checks(session: Session, actor: Actor, case_id: uuid.UUID) -> list[Check]:
    case = visible_case(session, actor, case_id)
    screening = latest_screening(session, case.id)
    if screening is None:
        return []
    return list(session.scalars(select(Check).where(Check.screening_id == screening.id)))


def decide_match(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    match_id: uuid.UUID,
    *,
    confirm: bool,
    reason: str,
    now: datetime,
) -> Match:
    case = editable_case(session, actor, case_id)
    screening = latest_screening(session, case.id)
    match = session.get(Match, match_id)
    if match is None or screening is None or match.screening_id != screening.id:
        raise NotFoundError("no such match in the case's latest screening")
    reason = reason.strip()
    if len(reason) < MIN_REASON:
        raise InvalidInputError(f"a decision needs a reason of at least {MIN_REASON} characters")
    if confirm and match.parent_id is not None:
        parent = session.get_one(Match, match.parent_id)
        if parent.status != "confirmed":
            raise ConflictError("confirm the candidate's own match that this one hangs off first")
    match.status = "confirmed" if confirm else "rejected"
    match.decided_by = actor.id
    match.decided_at = now
    match.decision_note = reason
    audit.append(
        session,
        actor_id=actor.id,
        action="match.decided",
        case_id=case.id,
        details={"match_id": str(match.id), "status": match.status},
        now=now,
    )
    return match


def draft_findings(
    session: Session, actor: Actor, case_id: uuid.UUID, policy: Policy, now: datetime
) -> int:
    """Draft a finding for each confirmed match, each discrepancy that stands, each relevant
    monitoring hit and each relevant image, unless one was drafted for it before."""
    case = editable_case(session, actor, case_id)
    screening = latest_screening(session, case.id)
    if screening is None:
        raise ConflictError("the case has not been screened")
    matches = {
        m.id: m for m in session.scalars(select(Match).where(Match.screening_id == screening.id))
    }
    if any(match.status == "pending" for match in matches.values()):
        raise ConflictError("decide every match before drafting findings")
    drafter = _Drafter(session, actor, case.id, policy, now)
    drafted = _drafted_refs(session, case.id)
    created = sum(
        drafter.from_match(match)
        for match in matches.values()
        if match.status == "confirmed" and match.id not in drafted
    )
    claims = {c.id: c for c in session.scalars(select(Claim).where(Claim.case_id == case.id))}
    declared_none = session.get_one(Subject, case.id).declared_no_interests
    for check in session.scalars(
        select(Check).where(Check.screening_id == screening.id, Check.outcome == "discrepancy")
    ):
        linked = matches.get(check.match_id) if check.match_id else None
        if check.id in drafted or (linked is not None and linked.status != "confirmed"):
            continue
        claim = claims.get(check.claim_id) if check.claim_id else None
        created += drafter.from_check(check, claim, linked, declared_none)
    created += _draft_from_hits(session, drafter, drafted)
    created += _draft_from_images(session, drafter, drafted)
    audit.append(
        session,
        actor_id=actor.id,
        action="findings.drafted",
        case_id=case.id,
        details={"created": created},
        now=now,
    )
    return created


def _drafted_refs(session: Session, case_id: uuid.UUID) -> set[uuid.UUID]:
    refs: set[uuid.UUID] = set()
    for row in session.execute(
        select(Finding.match_id, Finding.check_id, Finding.hit_id, Finding.image_id).where(
            Finding.case_id == case_id
        )
    ):
        refs.update(ref for ref in row if ref is not None)
    return refs


def _draft_from_hits(session: Session, drafter: "_Drafter", drafted: set[uuid.UUID]) -> int:
    """Relevant monitoring hits, cited with the hit's own evidence and any page saved
    from it. Undecided hits do not hold up drafting; they hold up approval."""
    created = 0
    hits = session.scalars(
        select(Hit).where(Hit.case_id == drafter.case_id, Hit.status == "relevant")
    )
    for hit in hits:
        if hit.id in drafted:
            continue
        source = drafter.policy.source(hit.source)
        published = hit.published_at.date().isoformat() if hit.published_at else None
        draft = drafting.media_mention(
            {
                "title": hit.title,
                "snippet": hit.snippet,
                "published": published,
                "target": hit.target,
                "matched": hit.matched,
            },
            (source.label.uk, source.label.en),
        )
        captures = session.scalars(select(Capture.screenshot_id).where(Capture.hit_id == hit.id))
        grading = _Grading(
            "adverse_media",
            source.reliability.value,
            suggest_credibility(Band(hit.band), 1).value,
        )
        drafter.add(draft, grading, [hit.evidence_id, *captures], hit_id=hit.id)
        created += 1
    return created


def _draft_from_images(session: Session, drafter: "_Drafter", drafted: set[uuid.UUID]) -> int:
    """Relevant images, cited with the file itself, the thumbnail it carried when that
    differs, and the hit whose page showed it. Two or more warnings that agree make the
    draft "probably true"; one makes it "possibly true", because metadata is easy to edit."""
    created = 0
    images = session.scalars(
        select(Image)
        .where(Image.case_id == drafter.case_id, Image.status == "relevant")
        .order_by(Image.added_at, Image.id)
    )
    for image in images:
        if image.id in drafted:
            continue
        codes = {SignalCode(entry["code"]) for entry in image.signals}
        draft = drafting.image_finding(
            {
                "file_name": image.file_name,
                "provenance": image.provenance,
                "depicts": image.depicts,
            },
            image.signals,
        )
        if codes & _HOSTILE_IMAGE:
            category = "hostile_state"
        elif image.provenance == "submitted":
            category = "identity"
        else:
            category = "adverse_media"
        evidence = [image.evidence_id]
        if SignalCode.THUMBNAIL_DIFFERS in codes and image.thumbnail_id:
            evidence.append(image.thumbnail_id)
        if image.hit_id:
            evidence.append(session.get_one(Hit, image.hit_id).evidence_id)
        warnings = len(codes & WARNINGS)
        credibility = Credibility.PROBABLY_TRUE if warnings >= 2 else Credibility.POSSIBLY_TRUE
        grading = _Grading(
            category,
            drafter.policy.source(IMAGE_SOURCE).reliability.value,
            credibility.value,
        )
        drafter.add(draft, grading, evidence, image_id=image.id)
        created += 1
    return created


@dataclass(frozen=True)
class _Grading:
    category: str
    reliability: str
    credibility: int


@dataclass(frozen=True)
class _Drafter:
    session: Session
    actor: Actor
    case_id: uuid.UUID
    policy: Policy
    now: datetime

    def from_match(self, match: Match) -> int:
        if match.source == "opensanctions":
            if match.parent_id is not None:
                draft, category = drafting.linked_listing(match.record, match.link), "sanctions"
            else:
                draft = drafting.direct_listing(match.record)
                category = "pep" if match.record.get("kind") == "pep" else "sanctions"
        elif match.source == "us_courtlistener":
            draft, category = drafting.court_case(match.record), "adverse_court"
        elif match.source == "hibp":
            draft, category = drafting.breach_exposure(match.record), "security_hygiene"
        else:
            # Register roles become findings through the checks that use them; an account
            # on a platform is the candidate's or not, and adverse in neither case.
            return 0
        evidence = [match.evidence_id]
        if match.parent_id is not None:
            evidence.append(self.session.get_one(Match, match.parent_id).evidence_id)
        grading = _Grading(
            category,
            self.policy.source(match.source).reliability.value,
            suggest_credibility(Band(match.band), 1).value,
        )
        self.add(draft, grading, evidence, match_id=match.id)
        return 1

    def from_check(
        self, check: Check, claim: Claim | None, linked: Match | None, declared_none: bool
    ) -> int:
        organisation = claim.organisation if claim else str(check.details.get("organisation", ""))
        draft = drafting.discrepancy(check.code, check.details, organisation, declared_none)
        category = CHECK_CATEGORY.get(CheckCode(check.code))
        if draft is None or category is None:
            return 0
        if linked is not None:
            source, band = linked.source, Band(linked.band)
        elif check.code in WEBSITE_CODES:
            # The registry is reliable about the domain; the domain says less about the
            # employer, which may have re-registered it or used another one before.
            source, band = str(check.details.get("source", "")), Band.POSSIBLE
        else:
            source, band = _CLAIM_SOURCES.get(claim.country if claim else "", ""), Band.STRONG
        sources = self.policy.sources
        reliability = sources[source].reliability.value if source in sources else "F"
        evidence = [
            ref for ref in (check.evidence_id, linked.evidence_id if linked else None) if ref
        ]
        grading = _Grading(category, reliability, suggest_credibility(band, 1).value)
        self.add(draft, grading, evidence, check_id=check.id)
        return 1

    def add(
        self,
        draft: drafting.Draft,
        grading: _Grading,
        evidence: Sequence[uuid.UUID],
        *,
        match_id: uuid.UUID | None = None,
        check_id: uuid.UUID | None = None,
        hit_id: uuid.UUID | None = None,
        image_id: uuid.UUID | None = None,
    ) -> Finding:
        defaults = self.policy.category(grading.category)
        finding = Finding(
            id=uuid.uuid4(),
            case_id=self.case_id,
            category=grading.category,
            title_uk=draft.title_uk,
            title_en=draft.title_en,
            statement_uk=draft.statement_uk,
            statement_en=draft.statement_en,
            reliability=grading.reliability,
            credibility=grading.credibility,
            likelihood=defaults.likelihood,
            impact=defaults.impact,
            match_id=match_id,
            check_id=check_id,
            hit_id=hit_id,
            image_id=image_id,
            created_by=self.actor.id,
            created_at=self.now,
            updated_at=self.now,
        )
        self.session.add(finding)
        self.session.flush()
        for evidence_id in dict.fromkeys(evidence):
            self.session.add(FindingEvidence(finding_id=finding.id, evidence_id=evidence_id))
        self.session.flush()
        return finding


def add_finding(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    data: FindingInput,
    policy: Policy,
    now: datetime,
) -> uuid.UUID:
    case = editable_case(session, actor, case_id)
    _validate(session, case.id, data, policy)
    draft = drafting.Draft(data.title_uk, data.title_en, data.statement_uk, data.statement_en)
    grading = _Grading(data.category, data.grade.reliability.value, data.grade.credibility.value)
    finding = _Drafter(session, actor, case.id, policy, now).add(draft, grading, data.evidence_ids)
    finding.likelihood, finding.impact = data.likelihood, data.impact
    audit.append(
        session,
        actor_id=actor.id,
        action="finding.added",
        case_id=case.id,
        details={"finding_id": str(finding.id), "category": data.category},
        now=now,
    )
    return finding.id


def update_finding(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    finding_id: uuid.UUID,
    data: FindingInput,
    policy: Policy,
    now: datetime,
) -> None:
    case = editable_case(session, actor, case_id)
    finding = _finding(session, case.id, finding_id)
    _validate(session, case.id, data, policy)
    finding.category = data.category
    finding.title_uk, finding.title_en = data.title_uk.strip(), data.title_en.strip()
    finding.statement_uk = data.statement_uk.strip()
    finding.statement_en = data.statement_en.strip()
    finding.reliability = data.grade.reliability.value
    finding.credibility = data.grade.credibility.value
    finding.likelihood, finding.impact = data.likelihood, data.impact
    finding.updated_at = now
    session.execute(delete(FindingEvidence).where(FindingEvidence.finding_id == finding.id))
    for evidence_id in dict.fromkeys(data.evidence_ids):
        session.add(FindingEvidence(finding_id=finding.id, evidence_id=evidence_id))
    audit.append(
        session,
        actor_id=actor.id,
        action="finding.updated",
        case_id=case.id,
        details={"finding_id": str(finding.id)},
        now=now,
    )


def delete_finding(
    session: Session, actor: Actor, case_id: uuid.UUID, finding_id: uuid.UUID, now: datetime
) -> None:
    case = editable_case(session, actor, case_id)
    finding = _finding(session, case.id, finding_id)
    session.delete(finding)
    audit.append(
        session,
        actor_id=actor.id,
        action="finding.deleted",
        case_id=case.id,
        details={"finding_id": str(finding_id)},
        now=now,
    )


def list_findings(session: Session, actor: Actor, case_id: uuid.UUID) -> list[Finding]:
    case = visible_case(session, actor, case_id)
    return list(
        session.scalars(
            select(Finding)
            .where(Finding.case_id == case.id)
            .order_by(Finding.created_at, Finding.id)
        )
    )


def finding_evidence(session: Session, finding_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        session.scalars(
            select(FindingEvidence.evidence_id).where(FindingEvidence.finding_id == finding_id)
        )
    )


def _finding(session: Session, case_id: uuid.UUID, finding_id: uuid.UUID) -> Finding:
    finding = session.get(Finding, finding_id)
    if finding is None or finding.case_id != case_id:
        raise NotFoundError("no such finding in this case")
    return finding


def _validate(session: Session, case_id: uuid.UUID, data: FindingInput, policy: Policy) -> None:
    policy.category(data.category)
    if data.likelihood not in SCALE or data.impact not in SCALE:
        raise InvalidInputError("likelihood and impact must be 1 to 5")
    for text in (data.title_uk, data.title_en, data.statement_uk, data.statement_en):
        if not text.strip():
            raise InvalidInputError("titles and statements are needed in Ukrainian and English")
    if not data.evidence_ids:
        raise InvalidInputError("a finding cites at least one piece of evidence")
    found = set(
        session.scalars(
            select(Evidence.id).where(
                Evidence.case_id == case_id, Evidence.id.in_(data.evidence_ids)
            )
        )
    )
    missing = set(data.evidence_ids) - found
    if missing:
        raise InvalidInputError(f"{len(missing)} evidence ids are not evidence of this case")
