"""A ceiling on request bodies, applied before any route reads one.

Multipart uploads are spooled to a temporary file before a route can look at their size,
and in the container that file lives in memory. So a body is refused by its declared
length before anything is read, and a body sent without one is counted as it arrives and
cut off at the ceiling.
"""

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from vetlab.core.images import MAX_IMAGE_BYTES
from vetlab.errors import VetlabError

MAX_BODY_BYTES = MAX_IMAGE_BYTES + 4 * 1024 * 1024  # the largest image, its form and framing


class BodyTooLarge(VetlabError):
    """A body sent without a length that turned out longer than the ceiling."""


class BodyLimit:
    def __init__(self, app: ASGIApp, max_bytes: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > self.max_bytes:
            refused = JSONResponse(
                {"error": f"the request body is larger than {self.max_bytes} bytes"}, 413
            )
            await refused(scope, receive, send)
            return
        seen = 0

        async def counted() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.max_bytes:
                    raise BodyTooLarge(f"the request body is larger than {self.max_bytes} bytes")
            return message

        await self.app(scope, counted, send)
