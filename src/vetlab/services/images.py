"""Images in a case: a photo of a diploma the candidate sent, a picture on a page that a hit
points at, a screenshot an analyst saved.

Each image is kept as received, as evidence. The inspector reports what its metadata says
and computes its fingerprints; this module places a GPS position in a country, compares
the image with the case's other images and with the reference library, and records the
signals. Then, like a hit, the analyst judges each image relevant or not, with a reason;
relevant ones become draft findings, and the case cannot be approved while any waits.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote, urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from vetlab.blobs import BlobStore
from vetlab.core.geo import CountryIndex, Place
from vetlab.core.imagehash import from_hex, to_hex
from vetlab.core.images import (
    MEDIA_TYPES,
    Depicts,
    DownloadedImage,
    Downloader,
    Fingerprint,
    ImageReport,
    Inspector,
    Known,
    Provenance,
    Signal,
    SignalCode,
    assess,
    similar,
    sniff_format,
)
from vetlab.core.risk import Policy
from vetlab.db.tables import Case, Evidence, Hit, Image, ReferenceImage
from vetlab.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from vetlab.services import audit
from vetlab.services.cases import active_consent, editable_case, visible_case
from vetlab.services.evidence import EvidenceWriter
from vetlab.services.review import MIN_REASON
from vetlab.services.users import Actor

SOURCE = "images"  # the policy's entry: reliability of image findings, the consent scope
IMAGE_STATUSES = ("pending", "relevant", "irrelevant")
_EVIDENCE_SOURCES = {
    Provenance.SUBMITTED: "candidate",
    Provenance.FOUND_ONLINE: "analyst",
    Provenance.OTHER: "analyst",
}


@dataclass(frozen=True)
class ImageTools:
    blobs: BlobStore
    policy: Policy
    inspector: Inspector
    downloader: Downloader | None
    countries: CountryIndex


@dataclass(frozen=True)
class Received:
    """An image as it reached the server, with the inspector's report on it."""

    data: bytes
    report: ImageReport
    downloaded: DownloadedImage | None = None


@dataclass(frozen=True)
class NewImage:
    provenance: Provenance
    depicts: Depicts
    note: str  # what it is, in the analyst's words
    file_name: str
    source_url: str | None = None  # where it was found; required for found_online
    hit_id: uuid.UUID | None = None  # the hit whose page showed it


def check_image(
    session: Session, actor: Actor, case_id: uuid.UUID, new: NewImage, tools: ImageTools
) -> Case:
    """Whether this actor may add this image to this case now. The API calls it before
    sending the file to the inspector, so no transaction stays open meanwhile."""
    case = editable_case(session, actor, case_id)
    scope = tools.policy.source(SOURCE).consent_scope
    if scope not in active_consent(session, case.id).scopes:
        raise ForbiddenError("the consent does not cover analysing images")
    if new.hit_id is not None:
        hit = session.get(Hit, new.hit_id)
        if hit is None or hit.case_id != case.id:
            raise NotFoundError("no such hit in this case")
    _check_new(new)
    return case


def _check_new(new: NewImage) -> None:
    if not 3 <= len(new.note.strip()) <= 2000:
        raise InvalidInputError("describe the image in 3 to 2000 characters")
    name = new.file_name.strip()
    if not 1 <= len(name) <= 255 or any(c in name for c in "/\\\x00"):
        raise InvalidInputError("a file name is 1 to 255 characters, without slashes")
    if (new.provenance is Provenance.FOUND_ONLINE) != (new.source_url is not None):
        raise InvalidInputError("an image found online needs the address it was found at")
    if new.source_url is not None:
        parts = urlsplit(new.source_url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise InvalidInputError(f"{new.source_url[:100]!r} is not a web address")
        if len(new.source_url) > 2048:
            raise InvalidInputError("the address is longer than 2048 characters")


def add_image(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    data: bytes,
    new: NewImage,
    tools: ImageTools,
    now: datetime,
) -> Image:
    """Check, inspect and record in one transaction; for the CLI and the demo."""
    check_image(session, actor, case_id, new, tools)
    sniff_format(data)
    received = Received(data, tools.inspector.inspect(data))
    return record_image(session, actor, case_id, new, received, tools, now)


def download_image(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    new: NewImage,
    tools: ImageTools,
    now: datetime,
) -> Image:
    """Download from `new.source_url`, inspect and record; for the CLI and the demo."""
    downloader = check_download(session, actor, case_id, new, tools)
    downloaded = downloader.download(new.source_url or "")
    received = Received(downloaded.data, tools.inspector.inspect(downloaded.data), downloaded)
    return record_image(session, actor, case_id, new, received, tools, now)


def check_download(
    session: Session, actor: Actor, case_id: uuid.UUID, new: NewImage, tools: ImageTools
) -> Downloader:
    if new.provenance is not Provenance.FOUND_ONLINE:
        raise InvalidInputError("a downloaded image is one found online")
    check_image(session, actor, case_id, new, tools)
    if tools.downloader is None:
        raise ConflictError("image download is not configured on this server")
    return tools.downloader


def record_image(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    new: NewImage,
    received: Received,
    tools: ImageTools,
    now: datetime,
) -> Image:
    case = check_image(session, actor, case_id, new, tools)
    data, report = received.data, received.report
    image_format = sniff_format(data)
    if report.facts.format != image_format:
        raise InvalidInputError(
            f"the file starts like {image_format} but decodes as {report.facts.format}"
        )
    same = session.scalar(
        select(Image.file_name)
        .join(Evidence, Evidence.id == Image.evidence_id)
        .where(Image.case_id == case.id, Evidence.sha256 == sha256(data).hexdigest())
    )
    if same is not None:
        raise ConflictError(f"this file is already in the case as {same}")
    images = list(session.scalars(select(Image).where(Image.case_id == case.id)))
    place = tools.countries.locate(report.facts.gps.point) if report.facts.gps else None
    near = similar(report.fingerprint, [_known(i, str(i.id), i.file_name) for i in images])
    references = [_known(r, str(r.id), r.label) for r in session.scalars(select(ReferenceImage))]
    signals = assess(
        report.facts,
        place=place,
        hostile_states=tools.policy.hostile_states,
        thumbnail=report.thumbnail,
        similar=near,
        references=similar(report.fingerprint, references),
    )
    evidence = _write_evidence(session, tools.blobs, case.id, new, received, now)
    image = Image(
        id=uuid.uuid4(),
        case_id=case.id,
        evidence_id=evidence[0],
        preview_id=evidence[1],
        thumbnail_id=evidence[2],
        provenance=new.provenance.value,
        depicts=new.depicts.value,
        source_url=new.source_url,
        note=new.note.strip(),
        file_name=new.file_name.strip(),
        format=image_format,
        width=report.facts.width,
        height=report.facts.height,
        facts=facts_json(report, place, tools.countries, len(data)),
        signals=[_signal_json(s, tools.countries) for s in signals],
        average_hash=to_hex(report.fingerprint.average),
        difference_hash=to_hex(report.fingerprint.difference),
        perceptual_hash=to_hex(report.fingerprint.perceptual),
        hit_id=new.hit_id,
        status="pending",
        added_by=actor.id,
        added_at=now,
    )
    session.add(image)
    session.flush()
    _mark_earlier(session, near, image)
    audit.append(
        session,
        actor_id=actor.id,
        action="image.added",
        case_id=case.id,
        details={
            "image_id": str(image.id),
            "provenance": image.provenance,
            "downloaded": received.downloaded is not None,
            "signals": sorted({s.code.value for s in signals}),
        },
        now=now,
    )
    return image


def _known(row: Image | ReferenceImage, ref: str, label: str) -> Known:
    return Known(
        ref,
        label,
        Fingerprint(
            from_hex(row.average_hash),
            from_hex(row.difference_hash),
            from_hex(row.perceptual_hash),
        ),
    )


def _mark_earlier(session: Session, near: list[tuple[Known, int]], image: Image) -> None:
    """An image that the new one nearly duplicates gets the signal too."""
    for known, distance in near:
        earlier = session.get_one(Image, uuid.UUID(known.ref))
        signal = Signal(
            SignalCode.NEAR_DUPLICATE,
            {"ref": str(image.id), "label": image.file_name, "distance": distance},
        )
        earlier.signals = [*earlier.signals, {"code": signal.code.value, "values": signal.values}]


def _write_evidence(
    session: Session,
    blobs: BlobStore,
    case_id: uuid.UUID,
    new: NewImage,
    received: Received,
    now: datetime,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None]:
    writer = EvidenceWriter(session, blobs, case_id)
    data, report, downloaded = received.data, received.report, received.downloaded
    locator = downloaded.final_url if downloaded else f"upload:{new.file_name.strip()}"
    descriptions = {
        Provenance.SUBMITTED: "Image submitted by the candidate",
        Provenance.FOUND_ONLINE: "Image found online",
        Provenance.OTHER: "Image added by the analyst",
    }
    original = writer.write(
        data,
        media_type=MEDIA_TYPES[report.facts.format],
        kind="image",
        source="image_download" if downloaded else _EVIDENCE_SOURCES[new.provenance],
        locator=locator,
        retrieved_at=downloaded.retrieved_at if downloaded else now,
        description=descriptions[new.provenance],
    )
    preview = writer.write(
        report.preview_png,
        media_type="image/png",
        kind="image_preview",
        source="inspector",
        locator=locator,
        retrieved_at=now,
        description="Preview of the image, re-encoded from its pixels",
    )
    thumbnail = (
        writer.write(
            report.thumbnail_png,
            media_type="image/png",
            kind="image_preview",
            source="inspector",
            locator=locator,
            retrieved_at=now,
            description="Thumbnail embedded in the image file, re-encoded",
        )
        if report.thumbnail_png
        else None
    )
    return original, preview, thumbnail


def facts_json(
    report: ImageReport, place: Place | None, countries: CountryIndex, size_bytes: int
) -> dict[str, Any]:
    facts, gps = report.facts, report.facts.gps
    return {
        "size_bytes": size_bytes,
        "has_exif": facts.has_exif,
        "camera_make": facts.camera_make,
        "camera_model": facts.camera_model,
        "software": facts.software,
        "taken_at": facts.taken_at,
        "modified_at": facts.modified_at,
        "offset": facts.offset,
        "orientation": facts.orientation,
        "gps": {"lat": gps.point.lat, "lon": gps.point.lon, "altitude_m": gps.altitude_m}
        if gps
        else None,
        "gps_note": facts.gps_note,
        "place": {
            "country": place.country,
            "names": list(countries.name(place.country)) if place.country else None,
            "nearby": sorted(place.nearby),
            "on_coast": place.on_coast,
        }
        if place
        else None,
        "creator_tool": facts.creator_tool,
        "history": list(facts.history),
        "decoder_notes": list(facts.decoder_notes),
        "thumbnail": {
            "changed_percent": report.thumbnail.changed_percent,
            "distance": report.thumbnail.distance,
        }
        if report.thumbnail
        else None,
    }


def _signal_json(signal: Signal, countries: CountryIndex) -> dict[str, Any]:
    """The signal, with country names beside the codes so the report needs no lookup."""
    values: dict[str, Any] = dict(signal.values)
    for key in ("country", "nearby"):
        codes = [code for code in str(values.get(key, "")).split(",") if code]
        if codes:
            names = [countries.name(code) for code in codes]
            values[f"{key}_uk"] = ", ".join(uk for uk, _ in names)
            values[f"{key}_en"] = ", ".join(en for _, en in names)
    return {"code": signal.code.value, "values": values}


def describe(
    data: bytes, inspector: Inspector, countries: CountryIndex, hostile_states: frozenset[str]
) -> dict[str, Any]:
    """What `vetlab image inspect` prints: one file on its own, outside any case."""
    image_format = sniff_format(data)
    report = inspector.inspect(data)
    place = countries.locate(report.facts.gps.point) if report.facts.gps else None
    signals = assess(
        report.facts, place=place, hostile_states=hostile_states, thumbnail=report.thumbnail
    )
    return {
        "format": image_format,
        "width": report.facts.width,
        "height": report.facts.height,
        "sha256": sha256(data).hexdigest(),
        "facts": facts_json(report, place, countries, len(data)),
        "signals": [_signal_json(signal, countries) for signal in signals],
        "hashes": {
            "average": to_hex(report.fingerprint.average),
            "difference": to_hex(report.fingerprint.difference),
            "perceptual": to_hex(report.fingerprint.perceptual),
        },
    }


def file_name_from(url: str) -> str:
    """The last part of a URL's path, as a file name for an image downloaded from it."""
    name = unquote(PurePosixPath(urlsplit(url).path).name)
    cleaned = "".join(c for c in name if c.isprintable() and c not in "/\\")
    return cleaned[:255] or "image"


def list_images(
    session: Session, actor: Actor, case_id: uuid.UUID, status: str | None = None
) -> list[Image]:
    case = visible_case(session, actor, case_id)
    query = select(Image).where(Image.case_id == case.id)
    if status is not None:
        if status not in IMAGE_STATUSES:
            raise InvalidInputError(f"status must be one of {', '.join(IMAGE_STATUSES)}")
        query = query.where(Image.status == status)
    return list(session.scalars(query.order_by(Image.added_at, Image.id)))


def decide_image(
    session: Session,
    actor: Actor,
    case_id: uuid.UUID,
    image_id: uuid.UUID,
    *,
    relevant: bool,
    reason: str,
    now: datetime,
) -> Image:
    case = editable_case(session, actor, case_id)
    image = session.get(Image, image_id)
    if image is None or image.case_id != case.id:
        raise NotFoundError("no such image in this case")
    reason = reason.strip()
    if len(reason) < MIN_REASON:
        raise InvalidInputError(f"a decision needs a reason of at least {MIN_REASON} characters")
    image.status = "relevant" if relevant else "irrelevant"
    image.decided_by = actor.id
    image.decided_at = now
    image.decision_note = reason
    audit.append(
        session,
        actor_id=actor.id,
        action="image.decided",
        case_id=case.id,
        details={"image_id": str(image.id), "status": image.status},
        now=now,
    )
    return image


def signals_of(image: Image) -> list[Signal]:
    return [
        Signal(SignalCode(entry["code"]), _flat(entry.get("values", {}))) for entry in image.signals
    ]


def _flat(values: Mapping[str, Any]) -> dict[str, str | int | float]:
    return {k: v for k, v in values.items() if isinstance(v, str | int | float)}
