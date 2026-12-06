"""Spike E: neutral STEP renderer prototype.

Loads a STEP file with the neutral reader, tessellates it with the verified
build123d call, projects the vertices orthographically for an isometric
view, shades triangles with flat Lambert shading from one fixed light,
depth-sorts back to front (painter's algorithm) and saves a PNG.

Usage:
    uv run python tools/spikes/render_spike.py <step_path> <out_png>
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from aturb.verify.step import load_step

IMAGE_SIZE = 800  # starting default
MARGIN_PX = 40  # starting default
TOLERANCE_MM = 0.1  # starting default
ANGULAR_TOLERANCE_RAD = 0.1  # starting default
BACKGROUND = (255, 255, 255)
BASE_COLOR = np.array([150.0, 170.0, 200.0])  # starting default
AMBIENT = 0.25  # starting default
# starting default, points toward the light
LIGHT_DIR = np.array([0.4, -0.6, 0.75])
AZIMUTH_RAD = math.radians(45.0)  # starting default
ELEVATION_RAD = math.radians(35.264)  # starting default (isometric)


def _rotation() -> np.ndarray:
    cos_az, sin_az = math.cos(AZIMUTH_RAD), math.sin(AZIMUTH_RAD)
    cos_el, sin_el = math.cos(ELEVATION_RAD), math.sin(ELEVATION_RAD)
    rot_z = np.array(
        [[cos_az, -sin_az, 0.0], [sin_az, cos_az, 0.0], [0.0, 0.0, 1.0]])
    rot_x = np.array(
        [[1.0, 0.0, 0.0], [0.0, cos_el, -sin_el], [0.0, sin_el, cos_el]])
    return rot_x @ rot_z


def _project(points: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Project 3D points to screen x/y and depth (larger = farther)."""
    rotated = points @ _rotation().T
    depth = rotated[:, 1]
    screen_y = rotated[:, 2]
    return rotated[:, 0], screen_y, depth


def _shade(normal: np.ndarray) -> tuple[int, int, int]:
    light = LIGHT_DIR / np.linalg.norm(LIGHT_DIR)
    intensity = AMBIENT + (1.0 - AMBIENT) * \
        max(0.0, float(np.dot(normal, light)))
    rgb = np.clip(BASE_COLOR * intensity, 0, 255)
    return int(rgb[0]), int(rgb[1]), int(rgb[2])


def render(step_path: Path, out_png: Path) -> dict:
    started = time.perf_counter()
    model = load_step(step_path)
    vertices, triangles = model.shape.tessellate(
        TOLERANCE_MM, ANGULAR_TOLERANCE_RAD)
    points = np.array([(v.X, v.Y, v.Z) for v in vertices], dtype=np.float64)
    tris = np.array(triangles, dtype=np.int64)

    rot = _rotation()
    tri_normals = np.cross(
        points[tris[:, 1]] - points[tris[:, 0]],
        points[tris[:, 2]] - points[tris[:, 0]],
    )
    norms = np.linalg.norm(tri_normals, axis=1)
    norms[norms == 0.0] = 1.0
    view_normals = tri_normals @ rot.T
    tris = tris[view_normals[:, 1] < 0.0]  # backface culling

    sx, sy, depth = _project(points)
    min_x, max_x = float(sx.min()), float(sx.max())
    min_y, max_y = float(sy.min()), float(sy.max())
    span = max(max_x - min_x, max_y - min_y) or 1.0
    scale = (IMAGE_SIZE - 2 * MARGIN_PX) / span
    cx, cy = (min_x + max_x) / 2.0, (min_y + max_y) / 2.0

    def to_px(x: float, y: float) -> tuple[float, float]:
        px = (x - cx) * scale + IMAGE_SIZE / 2.0
        py = IMAGE_SIZE / 2.0 - (y - cy) * scale
        return px, py

    order = sorted(
        range(len(tris)),
        key=lambda i: float(depth[tris[i]].mean()),
        reverse=True,
    )

    image = Image.new("RGB", (IMAGE_SIZE, IMAGE_SIZE), BACKGROUND)
    draw = ImageDraw.Draw(image)
    for i in order:
        a, b, c = tris[i]
        pa, pb, pc = points[a], points[b], points[c]
        normal = np.cross(pb - pa, pc - pa)
        norm = np.linalg.norm(normal)
        if norm == 0.0:
            continue
        color = _shade(normal / norm)
        poly = [
            to_px(float(sx[a]), float(sy[a])),
            to_px(float(sx[b]), float(sy[b])),
            to_px(float(sx[c]), float(sy[c])),
        ]
        draw.polygon(poly, fill=color, outline=color)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    image.save(out_png, format="PNG")
    elapsed = time.perf_counter() - started
    pixels = np.asarray(image)
    non_background = int(np.any(pixels != np.array(BACKGROUND), axis=2).sum())
    return {
        "triangles": len(tris),
        "vertices": len(points),
        "seconds": elapsed,
        "non_background_pixels": non_background,
    }


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: render_spike.py <step_path> <out_png>", file=sys.stderr)
        return 2
    step_path = Path(argv[1])
    out_png = Path(argv[2])
    if not step_path.is_file():
        print(f"error: no STEP file at {step_path}", file=sys.stderr)
        return 2
    stats = render(step_path, out_png)
    print(f"vertices: {stats['vertices']}")
    print(f"triangles: {stats['triangles']}")
    print(f"render_seconds: {stats['seconds']:.3f}")
    print(f"non_background_pixels: {stats['non_background_pixels']}")
    print(f"wrote: {out_png}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
