"""A small preview of a page screenshot for the report. The full screenshot stays in the
evidence store, hashed; the report shows the top of the page, scaled to the page width,
so that one capture does not add pages of image to the PDF."""

import io

from PIL import Image

PREVIEW_WIDTH_PX = 900
PREVIEW_HEIGHT_PX = 1100


def preview_png(png: bytes) -> bytes:
    with Image.open(io.BytesIO(png)) as image:
        image.load()
        scale = min(1.0, PREVIEW_WIDTH_PX / image.width)
        top = image.crop((0, 0, image.width, min(image.height, int(PREVIEW_HEIGHT_PX / scale))))
        if scale < 1.0:
            size = (PREVIEW_WIDTH_PX, max(1, round(top.height * scale)))
            top = top.resize(size, Image.Resampling.LANCZOS)
        out = io.BytesIO()
        top.convert("RGB").save(out, format="PNG")
        return out.getvalue()
