"""Writing evidence: the body goes to the blob store, its catalogue entry to the database.

Within one run the same body fetched from the same address is stored once, however many
matches or hits cite it.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy.orm import Session

from vetlab.blobs import BlobStore
from vetlab.db.tables import Evidence
from vetlab.sources.http import Fetched


@dataclass
class EvidenceWriter:
    session: Session
    blobs: BlobStore
    case_id: uuid.UUID
    screening_id: uuid.UUID | None = None
    _known: dict[tuple[str, str], uuid.UUID] = field(default_factory=dict)

    def response(self, source: str, fetched: Fetched, description: str) -> uuid.UUID:
        return self.write(
            fetched.body,
            media_type=fetched.media_type or "application/octet-stream",
            kind="api_response",
            source=source,
            locator=fetched.url,
            retrieved_at=fetched.retrieved_at,
            description=description,
        )

    def write(
        self,
        body: bytes,
        *,
        media_type: str,
        kind: str,
        source: str,
        locator: str,
        retrieved_at: datetime,
        description: str,
        snapshot_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        digest = self.blobs.put(body)
        known = self._known.get((digest, locator))
        if known is not None:
            return known
        evidence = Evidence(
            id=uuid.uuid4(),
            case_id=self.case_id,
            sha256=digest,
            size_bytes=len(body),
            media_type=media_type,
            kind=kind,
            source=source,
            locator=locator,
            retrieved_at=retrieved_at,
            screening_id=self.screening_id,
            snapshot_id=snapshot_id,
            description=description,
        )
        self.session.add(evidence)
        self.session.flush()
        self._known[(digest, locator)] = evidence.id
        return evidence.id
