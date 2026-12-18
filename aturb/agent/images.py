"""Prepare an image for a model request.

This module is imported lazily by its callers and never at CLI startup, so
the Pillow import stays out of the startup path.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image

from aturb.agent.types import ImageInput

MAX_SIDE_PX = 1600  # starting default
MAX_BYTES = 4_000_000  # starting default
JPEG_QUALITIES = (85, 70, 55, 40, 25)  # starting default
MAX_IMAGES_PER_REQUEST = 4  # starting default: matches hosted VLM 4-image request caps


def prepare_image(
    path: Path,
    label: str = "",
    *,
    max_side_px: int = MAX_SIDE_PX,
    max_bytes: int = MAX_BYTES,
) -> ImageInput:
    """Read an image file and return it as an ``ImageInput``.

    The image is converted to RGB and downscaled only when its longer side
    exceeds ``max_side_px`` (aspect ratio preserved, never upscaled). The
    result is encoded as PNG; when the PNG is larger than ``max_bytes`` the
    image is re-encoded as JPEG at decreasing quality levels until it fits.
    Raises ``ValueError`` when no encoding fits under ``max_bytes``.
    """
    path = Path(path)
    with Image.open(path) as opened:
        image = opened.convert("RGB")
    if max(image.size) > max_side_px:
        image.thumbnail((max_side_px, max_side_px), Image.Resampling.LANCZOS)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    data = buffer.getvalue()
    if len(data) <= max_bytes:
        return ImageInput(media_type="image/png", data=data, label=label)
    for quality in JPEG_QUALITIES:
        buffer = BytesIO()
        image.save(buffer, format="JPEG", quality=quality)
        data = buffer.getvalue()
        if len(data) <= max_bytes:
            return ImageInput(media_type="image/jpeg", data=data, label=label)
    raise ValueError(
        f"the image {path} cannot be encoded under {max_bytes} bytes")
