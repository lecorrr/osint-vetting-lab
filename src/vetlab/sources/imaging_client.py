"""Image downloads and inspections done by the capture service, in its own container.

The API keeps the bytes it receives as evidence and never decodes them; the service
decodes, and sends back what it found in this shape. Everything that comes back is checked
again here, because a service that renders hostile content is trusted with nothing.
"""

import base64
import binascii
from datetime import datetime
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from vetlab.core.geo import Coordinates
from vetlab.core.imagehash import from_hex, to_hex
from vetlab.core.images import (
    MAX_IMAGE_BYTES,
    DownloadedImage,
    Fingerprint,
    Gps,
    ImageFacts,
    ImageReport,
    ThumbnailCheck,
)
from vetlab.errors import InvalidInputError, SourceError
from vetlab.sources.capture_client import MAX_RESPONSE_BYTES, error_detail
from vetlab.sources.images import SOURCE

INSPECT_PATH = "/v1/images/inspect"
DOWNLOAD_PATH = "/v1/images/download"
MAX_PREVIEW_BYTES = 8 * 1024 * 1024
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_BASE64_IMAGE = (MAX_IMAGE_BYTES + 2) // 3 * 4
_BASE64_PREVIEW = (MAX_PREVIEW_BYTES + 2) // 3 * 4
_HEX = r"^[0-9a-f]{16}$"

type Format = Literal["JPEG", "PNG", "WEBP", "GIF", "TIFF"]
type MediaType = Literal["image/jpeg", "image/png", "image/webp", "image/gif", "image/tiff"]
type Line = Annotated[str, StringConstraints(max_length=200)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class InspectRequest(_Strict):
    data: str = Field(min_length=4, max_length=_BASE64_IMAGE)  # base64


class DownloadRequest(_Strict):
    url: str = Field(min_length=8, max_length=2048)


class GpsWire(_Strict):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    altitude_m: float | None = None


class FactsWire(_Strict):
    format: Format
    width: int = Field(ge=1, le=20_000)
    height: int = Field(ge=1, le=20_000)
    has_exif: bool
    camera_make: Line | None = None
    camera_model: Line | None = None
    software: Line | None = None
    taken_at: Line | None = None
    modified_at: Line | None = None
    offset: Line | None = None
    orientation: int | None = Field(default=None, ge=1, le=8)
    gps: GpsWire | None = None
    gps_note: Literal["incomplete", "zero", "out_of_range"] | None = None
    creator_tool: Line | None = None
    history: list[Line] = Field(default_factory=list, max_length=20)
    decoder_notes: list[Line] = Field(default_factory=list, max_length=10)


class ThumbnailWire(_Strict):
    changed_percent: float = Field(ge=0, le=100)
    distance: int = Field(ge=0, le=64)


class InspectResult(_Strict):
    facts: FactsWire
    average_hash: str = Field(pattern=_HEX)
    difference_hash: str = Field(pattern=_HEX)
    perceptual_hash: str = Field(pattern=_HEX)
    thumbnail: ThumbnailWire | None
    preview_png: str = Field(max_length=_BASE64_PREVIEW)
    thumbnail_png: str | None = Field(default=None, max_length=_BASE64_PREVIEW)

    @classmethod
    def of(cls, report: ImageReport) -> "InspectResult":
        facts = report.facts
        gps = facts.gps
        return cls(
            facts=FactsWire(
                format=facts.format,  # type: ignore[arg-type]  # checked by the validator
                width=facts.width,
                height=facts.height,
                has_exif=facts.has_exif,
                camera_make=facts.camera_make,
                camera_model=facts.camera_model,
                software=facts.software,
                taken_at=facts.taken_at,
                modified_at=facts.modified_at,
                offset=facts.offset,
                orientation=facts.orientation,
                gps=GpsWire(lat=gps.point.lat, lon=gps.point.lon, altitude_m=gps.altitude_m)
                if gps
                else None,
                gps_note=facts.gps_note,  # type: ignore[arg-type]  # checked by the validator
                creator_tool=facts.creator_tool,
                history=list(facts.history),
                decoder_notes=list(facts.decoder_notes),
            ),
            average_hash=to_hex(report.fingerprint.average),
            difference_hash=to_hex(report.fingerprint.difference),
            perceptual_hash=to_hex(report.fingerprint.perceptual),
            thumbnail=ThumbnailWire(
                changed_percent=report.thumbnail.changed_percent,
                distance=report.thumbnail.distance,
            )
            if report.thumbnail
            else None,
            preview_png=_encode(report.preview_png),
            thumbnail_png=_encode(report.thumbnail_png) if report.thumbnail_png else None,
        )

    def report(self) -> ImageReport:
        facts = self.facts
        gps = facts.gps
        return ImageReport(
            facts=ImageFacts(
                format=facts.format,
                width=facts.width,
                height=facts.height,
                has_exif=facts.has_exif,
                camera_make=facts.camera_make,
                camera_model=facts.camera_model,
                software=facts.software,
                taken_at=facts.taken_at,
                modified_at=facts.modified_at,
                offset=facts.offset,
                orientation=facts.orientation,
                gps=Gps(Coordinates(gps.lat, gps.lon), gps.altitude_m) if gps else None,
                gps_note=facts.gps_note,
                creator_tool=facts.creator_tool,
                history=tuple(facts.history),
                decoder_notes=tuple(facts.decoder_notes),
            ),
            fingerprint=Fingerprint(
                from_hex(self.average_hash),
                from_hex(self.difference_hash),
                from_hex(self.perceptual_hash),
            ),
            thumbnail=ThumbnailCheck(self.thumbnail.changed_percent, self.thumbnail.distance)
            if self.thumbnail
            else None,
            preview_png=_png(self.preview_png),
            thumbnail_png=_png(self.thumbnail_png) if self.thumbnail_png else None,
        )


class DownloadResult(_Strict):
    requested_url: str = Field(max_length=2048)
    final_url: str = Field(max_length=8192)
    media_type: MediaType
    retrieved_at: datetime
    data: str = Field(min_length=4, max_length=_BASE64_IMAGE)

    @classmethod
    def of(cls, image: DownloadedImage) -> "DownloadResult":
        return cls(
            requested_url=image.requested_url,
            final_url=image.final_url,
            media_type=image.media_type,  # type: ignore[arg-type]  # checked by the validator
            retrieved_at=image.retrieved_at,
            data=_encode(image.data),
        )

    def image(self) -> DownloadedImage:
        return DownloadedImage(
            self.requested_url,
            self.final_url,
            self.media_type,
            _decode(self.data),
            self.retrieved_at,
        )


class RemoteImaging:
    """The Inspector and the Downloader, both done by the capture service. The client
    carries the base URL, the token header and the timeout."""

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def inspect(self, data: bytes) -> ImageReport:
        body = self._post(INSPECT_PATH, InspectRequest(data=_encode(data)).model_dump())
        try:
            return InspectResult.model_validate_json(body).report()
        except (ValidationError, ValueError, InvalidInputError) as error:
            raise SourceError(SOURCE, "the capture service sent an unreadable answer") from error

    def download(self, url: str) -> DownloadedImage:
        body = self._post(DOWNLOAD_PATH, DownloadRequest(url=url).model_dump())
        try:
            return DownloadResult.model_validate_json(body).image()
        except (ValidationError, ValueError) as error:
            raise SourceError(SOURCE, "the capture service sent an unreadable answer") from error

    def _post(self, path: str, payload: dict[str, str]) -> bytes:
        try:
            response = self._client.post(path, json=payload)
        except httpx.HTTPError as error:
            raise SourceError(SOURCE, f"the capture service is unreachable: {error}") from error
        detail = error_detail(response)
        if response.status_code == 422:
            raise InvalidInputError(detail)
        if response.status_code != 200:
            raise SourceError(
                SOURCE, f"the capture service answered {response.status_code}: {detail}"
            )
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise SourceError(SOURCE, "the capture service sent more than the limit")
        return response.content


def _encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _decode(text: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except binascii.Error as error:
        raise ValueError("not base64") from error


def _png(text: str) -> bytes:
    data = _decode(text)
    if not data.startswith(PNG_SIGNATURE) or len(data) > MAX_PREVIEW_BYTES:
        raise ValueError("a preview must be a PNG within the size limit")
    return data
