"""Content-addressed evidence store: each file is kept once, under its SHA-256.

The hash in the database is the file's name, so evidence cannot be swapped without the
catalogue noticing, and reading checks the hash again. Writes go to a temporary file first
and are moved into place, so a power cut leaves either the whole file or none of it.
"""

import hashlib
import os
import re
import tempfile
from pathlib import Path

from vetlab.errors import VetlabError

_SHA256 = re.compile(r"[0-9a-f]{64}")


class EvidenceIntegrityError(VetlabError):
    """A stored evidence file is missing or no longer matches its hash."""


class BlobStore:
    def __init__(self, root: Path) -> None:
        self._root = root

    def put(self, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        path = self._path(digest)
        if path.exists():
            return digest
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".incoming-")
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            Path(temporary).replace(path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
        return digest

    def get(self, digest: str) -> bytes:
        try:
            data = self._path(digest).read_bytes()
        except FileNotFoundError:
            raise EvidenceIntegrityError(f"evidence {digest} is missing from the store") from None
        if hashlib.sha256(data).hexdigest() != digest:
            raise EvidenceIntegrityError(f"evidence {digest} no longer matches its hash")
        return data

    def delete(self, digest: str) -> None:
        self._path(digest).unlink(missing_ok=True)

    def _path(self, digest: str) -> Path:
        if not _SHA256.fullmatch(digest):
            raise ValueError(f"{digest!r} is not a SHA-256 hex digest")
        return self._root / digest[:2] / digest[2:4] / digest
