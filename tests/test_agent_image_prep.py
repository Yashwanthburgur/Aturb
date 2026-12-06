"""Tests for the image preparation helper."""

from __future__ import annotations

import io
import random
from pathlib import Path

import pytest
from PIL import Image

from aturb.agent.images import MAX_BYTES, MAX_SIDE_PX, prepare_image


def _write_image(path: Path, size: tuple[int, int], *, noise: bool = False) -> Path:
    image = Image.new("RGB", size)
    if noise:
        rng = random.Random(42)
        image.putdata([
            (rng.randrange(256), rng.randrange(256), rng.randrange(256))
            for _ in range(size[0] * size[1])
        ])
    else:
        image.paste((120, 140, 160), (0, 0, size[0], size[1]))
    image.save(path)
    return path


def _decode(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def test_small_image_is_not_upscaled_and_stays_png(tmp_path):
    source = _write_image(tmp_path / "small.png", (100, 50))

    result = prepare_image(source)

    assert result.media_type == "image/png"
    assert _decode(result.data).size == (100, 50)


def test_large_image_is_downscaled_preserving_aspect(tmp_path):
    source = _write_image(tmp_path / "large.png", (3200, 1600))

    result = prepare_image(source)

    assert _decode(result.data).size == (1600, 800)


def test_downscale_respects_a_custom_max_side(tmp_path):
    source = _write_image(tmp_path / "large.png", (800, 400))

    result = prepare_image(source, max_side_px=200)

    assert _decode(result.data).size == (200, 100)


def test_oversize_png_falls_back_to_jpeg(tmp_path):
    source = _write_image(tmp_path / "noise.png", (256, 256), noise=True)

    result = prepare_image(source, max_bytes=100_000)

    assert result.media_type == "image/jpeg"
    assert len(result.data) <= 100_000
    assert _decode(result.data).size == (256, 256)


def test_tiny_cap_raises_value_error(tmp_path):
    source = _write_image(tmp_path / "noise.png", (256, 256), noise=True)

    with pytest.raises(ValueError, match="cannot be encoded"):
        prepare_image(source, max_bytes=10)


def test_label_is_carried_through(tmp_path):
    source = _write_image(tmp_path / "small.png", (10, 10))

    result = prepare_image(source, label="front")

    assert result.label == "front"


def test_defaults_are_marked_as_starting_defaults():
    assert MAX_SIDE_PX == 1600
    assert MAX_BYTES == 4_000_000
