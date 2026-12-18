"""The /v1 routes for images in a case.

An upload or a download is rate-limited per user and runs in three steps, like a page
capture: the permission check in one transaction, the download and the inspection outside
any transaction (in the capture service when there is one), the record in another.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, UploadFile, status

from vetlab.api import schemas
from vetlab.api.routes import ActorDep, ClockDep, LimiterDep, WiringDep
from vetlab.core.images import (
    MAX_IMAGE_BYTES,
    Depicts,
    Provenance,
    reverse_search_links,
    reverse_search_withheld,
    sniff_format,
)
from vetlab.db.tables import Image
from vetlab.errors import InvalidInputError
from vetlab.services import images
from vetlab.services.images import NewImage, Received

router = APIRouter(prefix="/v1")


@router.post("/cases/{case_id}/images", status_code=status.HTTP_201_CREATED)
def upload_image(
    case_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
    form: Annotated[schemas.ImageForm, Form()],
    actor: ActorDep,
    wiring: WiringDep,
    clock: ClockDep,
    limiter: LimiterDep,
) -> schemas.ImageOut:
    limiter.check(f"image:{actor.id}")
    data = file.file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise InvalidInputError(f"an image must be {MAX_IMAGE_BYTES // (1024 * 1024)} MB or less")
    new = NewImage(
        Provenance(form.provenance),
        Depicts(form.depicts),
        form.note,
        file.filename or "image",
        form.source_url,
        form.hit_id,
    )
    with wiring.sessions.begin() as session:
        images.check_image(session, actor, case_id, new, wiring.images)
    sniff_format(data)
    received = Received(data, wiring.images.inspector.inspect(data))
    with wiring.sessions.begin() as session:
        image = images.record_image(session, actor, case_id, new, received, wiring.images, clock())
        return image_out(image)


@router.post("/cases/{case_id}/images/download", status_code=status.HTTP_201_CREATED)
def download_image(
    case_id: uuid.UUID,
    body: schemas.ImageDownloadIn,
    actor: ActorDep,
    wiring: WiringDep,
    clock: ClockDep,
    limiter: LimiterDep,
) -> schemas.ImageOut:
    limiter.check(f"image:{actor.id}")
    new = NewImage(
        Provenance.FOUND_ONLINE,
        Depicts(body.depicts),
        body.note,
        images.file_name_from(body.url),
        body.url,
        body.hit_id,
    )
    with wiring.sessions.begin() as session:
        downloader = images.check_download(session, actor, case_id, new, wiring.images)
    downloaded = downloader.download(body.url)
    received = Received(
        downloaded.data, wiring.images.inspector.inspect(downloaded.data), downloaded
    )
    with wiring.sessions.begin() as session:
        image = images.record_image(session, actor, case_id, new, received, wiring.images, clock())
        return image_out(image)


@router.get("/cases/{case_id}/images")
def list_images(
    case_id: uuid.UUID,
    actor: ActorDep,
    wiring: WiringDep,
    image_status: Annotated[str | None, Query(alias="status")] = None,
) -> list[schemas.ImageOut]:
    with wiring.sessions() as session:
        return [image_out(i) for i in images.list_images(session, actor, case_id, image_status)]


@router.post("/cases/{case_id}/images/{image_id}/decision")
def decide_image(
    case_id: uuid.UUID,
    image_id: uuid.UUID,
    body: schemas.ImageDecisionIn,
    actor: ActorDep,
    wiring: WiringDep,
    clock: ClockDep,
) -> schemas.ImageOut:
    with wiring.sessions.begin() as session:
        image = images.decide_image(
            session,
            actor,
            case_id,
            image_id,
            relevant=body.relevant,
            reason=body.reason,
            now=clock(),
        )
        return image_out(image)


def image_out(image: Image) -> schemas.ImageOut:
    provenance, depicts = Provenance(image.provenance), Depicts(image.depicts)
    return schemas.ImageOut(
        id=image.id,
        provenance=image.provenance,
        depicts=image.depicts,
        source_url=image.source_url,
        note=image.note,
        file_name=image.file_name,
        format=image.format,
        width=image.width,
        height=image.height,
        facts=image.facts,
        signals=image.signals,
        average_hash=image.average_hash,
        difference_hash=image.difference_hash,
        perceptual_hash=image.perceptual_hash,
        evidence_id=image.evidence_id,
        preview_id=image.preview_id,
        thumbnail_id=image.thumbnail_id,
        hit_id=image.hit_id,
        reverse_search=[
            schemas.SearchLinkOut(engine=link.engine, url=link.url)
            for link in reverse_search_links(provenance, depicts, image.source_url)
        ],
        reverse_search_withheld=reverse_search_withheld(provenance, depicts),
        status=image.status,
        decided_by=image.decided_by,
        decided_at=image.decided_at,
        decision_note=image.decision_note,
        added_at=image.added_at,
    )
