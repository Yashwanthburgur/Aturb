"""Tests for the neutral STEP renderer."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from aturb.verify.render import (
    VIEWS,
    contact_sheet,
    render_view,
    render_views,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = REPO_ROOT / "packs" / "stub" / "fixtures" / "plate_2holes.step"


def test_render_view_writes_a_png_of_the_requested_size(tmp_path):
    out = render_view(FIXTURE, "iso", tmp_path / "iso.png", size_px=200)

    assert out.is_file()
    with Image.open(out) as image:
        assert image.size == (200, 200)
        assert image.format == "PNG"


def test_render_view_rejects_an_unknown_view(tmp_path):
    with pytest.raises(ValueError, match="unknown view"):
        render_view(FIXTURE, "sideways", tmp_path / "x.png")


def test_render_is_not_a_uniform_color(tmp_path):
    out = render_view(FIXTURE, "iso", tmp_path / "iso.png", size_px=200)

    pixels = np.asarray(Image.open(out).convert("RGB"))
    assert len(np.unique(pixels.reshape(-1, 3), axis=0)) > 2


def test_top_view_has_dark_edge_pixels_on_the_plate_outline(tmp_path):
    out = render_view(FIXTURE, "top", tmp_path / "top.png", size_px=400)

    pixels = np.asarray(Image.open(out).convert("RGB"))
    dark = np.all(pixels < 100, axis=2)
    assert dark.sum() > 50


def test_render_is_byte_identical_across_calls(tmp_path):
    first = render_view(FIXTURE, "iso", tmp_path / "a.png", size_px=200)
    second = render_view(FIXTURE, "iso", tmp_path / "b.png", size_px=200)

    assert first.read_bytes() == second.read_bytes()


def test_render_views_writes_every_view(tmp_path):
    paths = render_views(FIXTURE, tmp_path / "views", size_px=200)

    assert set(paths) == {"iso", "front", "top", "right"}
    for name, path in paths.items():
        assert path.is_file()
        assert path.name == f"{name}.png"
        with Image.open(path) as image:
            assert image.size == (200, 200)


def test_render_views_is_deterministic(tmp_path):
    first = render_views(FIXTURE, tmp_path / "a", size_px=200)
    second = render_views(FIXTURE, tmp_path / "b", size_px=200)

    for name in first:
        assert first[name].read_bytes() == second[name].read_bytes()


def test_contact_sheet_tiles_the_views_in_a_2x2_grid(tmp_path):
    paths = render_views(FIXTURE, tmp_path / "views", size_px=200)

    sheet = contact_sheet(paths, tmp_path / "sheet.png")

    assert sheet.is_file()
    with Image.open(sheet) as image:
        assert image.size == (400, 400)


def test_contact_sheet_is_deterministic(tmp_path):
    paths = render_views(FIXTURE, tmp_path / "views", size_px=200)

    first = contact_sheet(paths, tmp_path / "a.png")
    second = contact_sheet(paths, tmp_path / "b.png")

    assert first.read_bytes() == second.read_bytes()


def test_views_cover_the_four_documented_directions():
    assert set(VIEWS) == {"iso", "front", "top", "right"}
