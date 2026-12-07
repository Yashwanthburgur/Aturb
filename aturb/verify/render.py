"""Neutral STEP renderer.

Renders a STEP file to PNG images with numpy and Pillow. The module is
CAD-neutral: it knows nothing about any CAD system, only about the neutral
STEP reader of the core.

Axis convention
---------------
The STEP file's +Z is up. Each view in ``VIEWS`` names a ``forward`` vector
(the direction from the object toward the camera) and an ``up`` hint. The
screen basis is built as ``right = normalize(cross(up, forward))`` and
``up' = cross(forward, right)``, so the screen x axis is ``right``, the
screen y axis is ``up'`` (up on the image) and the depth is
``dot(point, forward)`` (larger = closer to the camera).

- ``iso``:   camera at (-X, -Y, +Z), up hint +Z (isometric).
- ``front``: camera at -Y looking toward +Y; screen x = +X, screen y = +Z.
- ``top``:   camera at +Z looking down; screen x = +X, screen y = +Y.
- ``right``: camera at +X looking toward -X; screen x = +Y, screen y = +Z.

Depth handling
--------------
A deterministic numpy z-buffer: every triangle is rasterized with
barycentric interpolation and the nearest depth wins per pixel, so concave
overlaps are handled correctly and the result does not depend on the
triangle order. Back faces are culled before rasterization.

Edges
-----
Sharp shape edges are drawn after shading as polylines, sampled with
``edge.positions(deflection=...)`` and depth-tested against the z-buffer
with a small bias: visible edge pixels are drawn dark, hidden edge pixels
in a lighter gray. Both passes are deterministic.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from aturb.verify.step import load_step

SIZE_PX = 800  # starting default
MARGIN_PX = 40  # starting default
TOLERANCE_MM = 0.1  # starting default
ANGULAR_TOLERANCE_RAD = 0.1  # starting default
EDGE_DEFLECTION_MM = 0.1  # starting default
EDGE_BIAS = 0.02  # starting default, depth bias for edge visibility
AMBIENT = 0.25  # starting default
BACKGROUND = (255, 255, 255)
BASE_COLOR = np.array([150.0, 170.0, 200.0])  # starting default
EDGE_COLOR = (40, 40, 40)
HIDDEN_EDGE_COLOR = (200, 200, 200)
LIGHT_DIR = np.array([0.4, -0.6, 0.75])  # starting default, toward the light

VIEWS = {
    "iso": {"forward": (-1.0, -1.0, 1.0), "up": (0.0, 0.0, 1.0)},
    "front": {"forward": (0.0, -1.0, 0.0), "up": (0.0, 0.0, 1.0)},
    "top": {"forward": (0.0, 0.0, 1.0), "up": (0.0, 1.0, 0.0)},
    "right": {"forward": (1.0, 0.0, 0.0), "up": (0.0, 0.0, 1.0)},
}


def _basis(view: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return the (right, up, forward) orthonormal basis of a view."""
    spec = VIEWS[view]
    forward = np.array(spec["forward"], dtype=np.float64)
    forward = forward / np.linalg.norm(forward)
    up_hint = np.array(spec["up"], dtype=np.float64)
    right = np.cross(up_hint, forward)
    right = right / np.linalg.norm(right)
    up = np.cross(forward, right)
    return right, up, forward


def _shade(normal: np.ndarray) -> np.ndarray:
    light = LIGHT_DIR / np.linalg.norm(LIGHT_DIR)
    intensity = AMBIENT + (1.0 - AMBIENT) * \
        max(0.0, float(np.dot(normal, light)))
    return np.clip(BASE_COLOR * intensity, 0, 255).astype(np.uint8)


def _rasterize(
    points: np.ndarray,
    tris: np.ndarray,
    sx: np.ndarray,
    sy: np.ndarray,
    depth: np.ndarray,
    size_px: int,
    scale: float,
    cx: float,
    cy: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Rasterize triangles into a color image and a z-buffer."""
    image = np.full((size_px, size_px, 3), BACKGROUND, dtype=np.uint8)
    zbuf = np.full((size_px, size_px), -np.inf, dtype=np.float64)
    px = (sx - cx) * scale + size_px / 2.0
    py = size_px / 2.0 - (sy - cy) * scale
    for a, b, c in tris:
        xs = np.array([px[a], px[b], px[c]])
        ys = np.array([py[a], py[b], py[c]])
        ds = np.array([depth[a], depth[b], depth[c]])
        x0 = max(int(np.floor(xs.min())), 0)
        x1 = min(int(np.ceil(xs.max())), size_px - 1)
        y0 = max(int(np.floor(ys.min())), 0)
        y1 = min(int(np.ceil(ys.max())), size_px - 1)
        if x1 < x0 or y1 < y0:
            continue
        normal = np.cross(points[b] - points[a], points[c] - points[a])
        norm = np.linalg.norm(normal)
        if norm == 0.0:
            continue
        color = _shade(normal / norm)
        det = (ys[1] - ys[2]) * (xs[0] - xs[2]) + \
            (xs[2] - xs[1]) * (ys[0] - ys[2])
        if abs(det) < 1e-12:
            continue
        gx, gy = np.meshgrid(
            np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        w0 = ((ys[1] - ys[2]) * (gx - xs[2]) +
              (xs[2] - xs[1]) * (gy - ys[2])) / det
        w1 = ((ys[2] - ys[0]) * (gx - xs[2]) +
              (xs[0] - xs[2]) * (gy - ys[2])) / det
        w2 = 1.0 - w0 - w1
        inside = (w0 >= 0.0) & (w1 >= 0.0) & (w2 >= 0.0)
        if not inside.any():
            continue
        z = w0 * ds[0] + w1 * ds[1] + w2 * ds[2]
        region = zbuf[y0:y1 + 1, x0:x1 + 1]
        closer = inside & (z > region)
        if not closer.any():
            continue
        region[closer] = z[closer]
        image[y0:y1 + 1, x0:x1 + 1][closer] = color
    return image, zbuf


def _draw_edges(
    image: np.ndarray,
    zbuf: np.ndarray,
    model,
    right: np.ndarray,
    up: np.ndarray,
    forward: np.ndarray,
    size_px: int,
    scale: float,
    cx: float,
    cy: float,
) -> None:
    """Draw the sharp edges, depth-tested against the z-buffer."""
    for edge in model.shape.edges():
        samples = edge.positions(deflection=EDGE_DEFLECTION_MM)
        if len(samples) < 2:
            continue
        pts = np.array([(p.X, p.Y, p.Z) for p in samples], dtype=np.float64)
        sx = pts @ right
        sy = pts @ up
        depth = pts @ forward
        px = (sx - cx) * scale + size_px / 2.0
        py = size_px / 2.0 - (sy - cy) * scale
        for i in range(len(pts) - 1):
            steps = max(
                int(max(abs(px[i + 1] - px[i]), abs(py[i + 1] - py[i]))) + 1, 1)
            xs = np.linspace(px[i], px[i + 1], steps + 1)
            ys = np.linspace(py[i], py[i + 1], steps + 1)
            ds = np.linspace(depth[i], depth[i + 1], steps + 1)
            for x, y, d in zip(xs, ys, ds, strict=True):
                ix, iy = int(round(x)), int(round(y))
                if not (0 <= ix < size_px and 0 <= iy < size_px):
                    continue
                if d >= zbuf[iy, ix] - EDGE_BIAS:
                    image[iy, ix] = EDGE_COLOR
                else:
                    image[iy, ix] = HIDDEN_EDGE_COLOR


def render_view(
    step_path: Path,
    view: str,
    out_path: Path,
    size_px: int = SIZE_PX,
) -> Path:
    """Render one view of a STEP file to a PNG and return the path."""
    if view not in VIEWS:
        raise ValueError(
            f"unknown view {view!r}; expected one of {sorted(VIEWS)}")
    model = load_step(step_path)
    vertices, triangles = model.shape.tessellate(
        TOLERANCE_MM, ANGULAR_TOLERANCE_RAD)
    points = np.array([(v.X, v.Y, v.Z) for v in vertices], dtype=np.float64)
    tris = np.array(triangles, dtype=np.int64)
    right, up, forward = _basis(view)

    normals = np.cross(
        points[tris[:, 1]] - points[tris[:, 0]],
        points[tris[:, 2]] - points[tris[:, 0]],
    )
    facing = normals @ forward
    tris = tris[facing > 0.0]  # backface culling

    sx = points @ right
    sy = points @ up
    depth = points @ forward
    min_x, max_x = float(sx.min()), float(sx.max())
    min_y, max_y = float(sy.min()), float(sy.max())
    span = max(max_x - min_x, max_y - min_y) or 1.0
    scale = (size_px - 2 * MARGIN_PX) / span
    cx, cy = (min_x + max_x) / 2.0, (min_y + max_y) / 2.0

    image, zbuf = _rasterize(points, tris, sx, sy,
                             depth, size_px, scale, cx, cy)
    _draw_edges(image, zbuf, model, right, up, forward, size_px, scale, cx, cy)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(image, mode="RGB").save(out_path, format="PNG")
    return out_path


def render_views(
    step_path: Path,
    out_dir: Path,
    views: tuple[str, ...] = ("iso", "front", "top", "right"),
    size_px: int = SIZE_PX,
) -> dict[str, Path]:
    """Render every named view into ``<out_dir>/<view>.png``."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    return {
        view: render_view(step_path, view, out_dir / f"{view}.png", size_px)
        for view in views
    }


def contact_sheet(paths: dict[str, Path], out_path: Path) -> Path:
    """Tile the views into a deterministic 2 x 2 contact sheet."""
    order = ("iso", "front", "top", "right")
    tiles = [(name, paths[name]) for name in order if name in paths]
    if not tiles:
        raise ValueError("no views to tile")
    size = Image.open(tiles[0][1]).size
    sheet = Image.new("RGB", (size[0] * 2, size[1] * 2), BACKGROUND)
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()
    for index, (name, path) in enumerate(tiles):
        tile = Image.open(path).convert("RGB")
        x = (index % 2) * size[0]
        y = (index // 2) * size[1]
        sheet.paste(tile, (x, y))
        draw.text((x + 8, y + 8), name, fill=EDGE_COLOR, font=font)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="PNG")
    return out_path
