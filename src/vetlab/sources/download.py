"""Downloading a bulk file to disk, hashing it on the way."""

import hashlib
import tempfile
from dataclasses import dataclass
from pathlib import Path

import httpx

from vetlab.errors import SourceError


@dataclass(frozen=True)
class Downloaded:
    path: Path
    sha256: str
    size_bytes: int


def download(
    client: httpx.Client, url: str, directory: Path, *, source: str, max_bytes: int
) -> Downloaded:
    """Stream `url` into a new file in `directory`; refuse anything over `max_bytes`.

    The file is written under a temporary name and renamed when complete, so a failed or
    interrupted download never leaves a file that looks finished.
    """
    name = url.rstrip("/").rsplit("/", 1)[-1] or "download"
    digest = hashlib.sha256()
    size = 0
    with tempfile.NamedTemporaryFile(
        dir=directory, prefix=".download-", suffix=f"-{name}", delete=False
    ) as handle:
        partial = Path(handle.name)
        try:
            with client.stream("GET", url) as response:
                if response.status_code != 200:
                    raise SourceError(source, f"{url} answered HTTP {response.status_code}")
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        raise SourceError(source, f"{url} is larger than {max_bytes} bytes")
                    digest.update(chunk)
                    handle.write(chunk)
        except httpx.HTTPError as error:
            partial.unlink(missing_ok=True)
            raise SourceError(source, f"could not download {url}: {error}") from error
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
    final = partial.with_name(name)
    partial.replace(final)
    return Downloaded(final, digest.hexdigest(), size)
