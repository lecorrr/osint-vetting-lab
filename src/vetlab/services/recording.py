"""Writing a screening's results: evidence, matches and checks, each tied to the screening.

Evidence is stored through EvidenceWriter, once per screening for each distinct body and
address. Register records are stored as JSON with the snapshot they came from, so
a finding can be traced to the exact file that was imported.
"""

import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from vetlab.blobs import BlobStore
from vetlab.core.claims import Check as CoreCheck
from vetlab.core.model import MatchAssessment
from vetlab.db.registry import SnapshotInfo
from vetlab.db.tables import Check, Match
from vetlab.services.evidence import EvidenceWriter
from vetlab.sources.http import Fetched


def jsonable(value: object) -> Any:
    """Dates, decimals and tuples as JSON can hold them."""
    if isinstance(value, Mapping):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [jsonable(item) for item in value]
    if isinstance(value, date | datetime):
        return value.isoformat()
    if isinstance(value, Decimal | uuid.UUID):
        return str(value)
    return value


@dataclass
class Recorder:
    session: Session
    blobs: BlobStore
    case_id: uuid.UUID
    screening_id: uuid.UUID
    started_at: datetime
    matches: list[Match] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.evidence = EvidenceWriter(self.session, self.blobs, self.case_id, self.screening_id)

    def api_evidence(self, source: str, fetched: Fetched, description: str) -> uuid.UUID:
        return self.evidence.response(source, fetched, description)

    def record_evidence(
        self,
        source: str,
        snapshot: SnapshotInfo,
        locator: str,
        record: Mapping[str, object],
        description: str,
    ) -> uuid.UUID:
        body = json.dumps(
            {
                "source": source,
                "snapshot": {
                    "file_name": snapshot.file_name,
                    "sha256": snapshot.sha256,
                    "imported": jsonable(snapshot.activated_at),
                },
                "record": jsonable(record),
            },
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        ).encode()
        return self.evidence.write(
            body,
            media_type="application/json",
            kind="register_record",
            source=source,
            locator=locator,
            retrieved_at=self.started_at,
            description=description,
            snapshot_id=snapshot.id,
        )

    def match(
        self,
        *,
        source: str,
        target: str,
        record_ref: str,
        record: Mapping[str, object],
        assessment: MatchAssessment,
        evidence_id: uuid.UUID,
        link: Sequence[Mapping[str, object]] = (),
        parent: Match | None = None,
    ) -> Match:
        match = Match(
            id=uuid.uuid4(),
            case_id=self.case_id,
            screening_id=self.screening_id,
            parent_id=parent.id if parent else None,
            source=source,
            target=target,
            record_ref=record_ref,
            record=jsonable(record),
            link=jsonable(list(link)),
            score=Decimal(str(assessment.score)),
            band=assessment.band.value,
            reasons=[
                {"code": reason.code.value, "values": jsonable(reason.values)}
                for reason in assessment.reasons
            ],
            evidence_id=evidence_id,
            status="pending",
        )
        self.session.add(match)
        self.session.flush()
        self.matches.append(match)
        return match

    def check(
        self,
        check: CoreCheck,
        *,
        claim_id: uuid.UUID | None = None,
        match_id: uuid.UUID | None = None,
        evidence_id: uuid.UUID | None = None,
    ) -> Check:
        row = Check(
            id=uuid.uuid4(),
            case_id=self.case_id,
            screening_id=self.screening_id,
            claim_id=claim_id,
            match_id=match_id,
            outcome=check.outcome.value,
            code=check.code.value,
            severity=check.severity.value if check.severity else None,
            details=dict(check.values),
            evidence_id=evidence_id,
        )
        self.session.add(row)
        self.session.flush()
        self.checks.append(row)
        return row
