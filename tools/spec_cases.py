"""Deterministic synthetic 2D engineering drawings for the Phase 23 benchmark.

Every case is a crisp, high-contrast PNG rendered with Pillow in seconds,
offline. The drawings carry only declarative intent: overall dimensions, hole
callouts, material, units, projection and scale. Nothing here names a CAD
system. Pillow is imported lazily inside the builders so importing this module
never pulls PIL into the startup path.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SpecCase:
    """One benchmark case: a drawing and the facts a reader must extract."""

    case_id: str
    size: tuple[int, int]
    summary: str
    material: str
    units: str
    projection: str  # "first", "third" or "unknown" (omitted on the sheet)
    scale: str
    thickness_mm: float | None
    hole_count: int | None
    hole_diameters_mm: tuple[float, ...]
    # (id, feature, value) in case units
    dimensions: tuple[tuple[str, str, float], ...]
    chain: tuple[str, tuple[str, ...]] | None = None
    oversized: bool = False


def _font(size: int):
    from PIL import ImageFont
    try:
        return ImageFont.truetype("arial.ttf", size)
    except OSError:
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            return ImageFont.load_default()


def _sheet(size, title_lines):
    from PIL import Image, ImageDraw
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    width, height = size
    draw.rectangle([20, 20, width - 20, height - 20], outline="black", width=3)
    box_w, box_h = 460, 40 + 34 * len(title_lines)
    x0, y0 = width - 40 - box_w, height - 40 - box_h
    draw.rectangle([x0, y0, x0 + box_w, y0 + box_h], outline="black", width=2)
    font = _font(26)
    for index, line in enumerate(title_lines):
        draw.text((x0 + 16, y0 + 16 + 34 * index),
                  line, fill="black", font=font)
    return image, draw


def _dim_h(draw, x1, x2, y, label, font):
    draw.line([(x1, y), (x2, y)], fill="black", width=2)
    for x in (x1, x2):
        draw.line([(x, y - 10), (x, y + 10)], fill="black", width=2)
    draw.text(((x1 + x2) // 2 - 60, y + 12), label, fill="black", font=font)


def _dim_v(draw, x, y1, y2, label, font):
    draw.line([(x, y1), (x, y2)], fill="black", width=2)
    for y in (y1, y2):
        draw.line([(x - 10, y), (x + 10, y)], fill="black", width=2)
    draw.text((x - 150, (y1 + y2) // 2), label, fill="black", font=font)


def _holes(draw, centers, radius, label, font):
    for cx, cy in centers:
        draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius],
                     outline="black", width=3)
        draw.line([(cx - radius - 8, cy), (cx + radius + 8, cy)],
                  fill="black", width=1)
        draw.line([(cx, cy - radius - 8), (cx, cy + radius + 8)],
                  fill="black", width=1)
    if centers:
        cx, cy = centers[0]
        draw.text((cx - 40, cy - radius - 50), label, fill="black", font=font)


def _plate(case, holes, hole_label, notes=(), title_extra=()):
    image, draw = _sheet(case.size, _title(case, title_extra))
    font = _font(30)
    draw.rectangle([300, 200, 900, 500], outline="black", width=4)
    _dim_h(draw, 300, 900, 560,
           f"{case.dimensions[0][2]:g} {case.units}", font)
    _dim_v(draw, 240, 200, 500,
           f"{case.dimensions[1][2]:g} {case.units}", font)
    _holes(draw, holes, 26, hole_label, font)
    for index, note in enumerate(notes):
        draw.text((60, 90 + 40 * index), note, fill="black", font=font)
    return image


def _title(case, extra=()):
    lines = [f"MATERIAL: {case.material}", f"UNITS: {case.units}"]
    if case.projection != "unknown":
        lines.append(f"PROJECTION: {case.projection.upper()} ANGLE")
    lines.append(f"SCALE: {case.scale}")
    if case.thickness_mm is not None:
        value = (case.thickness_mm if case.units == "mm"
                 else case.thickness_mm / 25.4)
        lines.append(f"THICKNESS: {value:g} {case.units}")
    lines.extend(extra)
    return lines


def _u_channel(case):
    image, draw = _sheet(case.size, _title(case))
    font = _font(30)
    draw.rectangle([300, 300, 900, 380], outline="black", width=4)  # base
    draw.rectangle([300, 180, 380, 300], outline="black",
                   width=4)  # left flange
    draw.rectangle([820, 180, 900, 300], outline="black",
                   width=4)  # right flange
    _dim_h(draw, 300, 900, 460, "80 mm", font)
    _dim_v(draw, 240, 300, 380, "40 mm", font)
    _dim_v(draw, 960, 180, 300, "25 mm", font)
    draw.text((330, 400), "R2 INNER BEND", fill="black", font=font)
    _holes(draw, [(500, 340), (700, 340)], 22, "2x D6 mm THRU", font)
    return image


def _chain_bracket(case):
    image, draw = _sheet(case.size, _title(case))
    font = _font(30)
    draw.rectangle([300, 300, 900, 380], outline="black", width=4)  # base
    draw.rectangle([300, 180, 380, 300], outline="black", width=4)  # flange
    _dim_h(draw, 300, 900, 470, "80 mm OVERALL", font)
    for x1, x2, label in ((300, 450, "20 mm"), (450, 750, "35 mm"), (750, 900, "20 mm")):
        _dim_h(draw, x1, x2, 540, label, font)
    draw.text((320, 240), "L-BRACKET", fill="black", font=font)
    return image


def _oversized(case):
    image, draw = _sheet(case.size, _title(case))
    font = _font(48)
    draw.rectangle([300, 200, 1500, 800], outline="black", width=6)
    _dim_h(draw, 300, 1500, 900, "120 mm", font)
    _dim_v(draw, 220, 200, 800, "60 mm", font)
    _holes(draw, [(600, 500), (1200, 500)], 50, "2x D10 mm THRU", font)
    return image


def _clean_plate(case):
    """The clean plate states its hole pattern and tolerance explicitly."""
    return _plate(case, [(400, 280), (800, 280), (400, 420), (800, 420)],
                  "4x D6 mm THRU",
                  notes=("HOLES: 60 mm x 20 mm PATTERN (10 mm EDGE INSET)",),
                  title_extra=("TOL: +/-0.1 mm",))


_BUILDERS = {
    "clean_plate_mm": _clean_plate,
    "u_channel_missing_proj": _u_channel,
    "chain_mismatch_bracket": _chain_bracket,
    "imperial_plate_in": lambda c: _plate(
        c, [(500, 350), (700, 350)], "2x D0.50 in THRU"),
    "oversized_tiled_plate": _oversized,
}

CASES: tuple[SpecCase, ...] = (
    SpecCase("clean_plate_mm", (1200, 800), "Rectangular mounting plate",
             "Mild Steel", "mm", "third", "1:1", 6.0, 4, (6.0,),
             (("overall_length", "overall length", 80.0),
              ("overall_width", "overall width", 40.0))),
    SpecCase("u_channel_missing_proj", (1200, 800), "U-channel bracket",
             "Mild Steel", "mm", "unknown", "1:1", 2.0, 2, (6.0,),
             (("overall_length", "overall length", 80.0),
              ("overall_width", "overall width", 40.0),
              ("flange_height", "flange height", 25.0))),
    SpecCase("chain_mismatch_bracket", (1200, 800), "L-bracket",
             "Mild Steel", "mm", "first", "1:1", 4.0, None, (),
             (("overall_length", "overall length", 80.0),
              ("span_a", "left span", 20.0), ("span_b", "middle span", 35.0),
              ("span_c", "right span", 20.0)),
             chain=("overall_length", ("span_a", "span_b", "span_c"))),
    SpecCase("imperial_plate_in", (1200, 800), "Imperial mounting plate",
             "Mild Steel", "in", "third", "1:1", 6.35, 2, (12.7,),
             (("overall_length", "overall length", 4.0),
              ("overall_width", "overall width", 2.0))),
    SpecCase("oversized_tiled_plate", (2400, 1800), "Oversized tiled plate",
             "AL 6061", "mm", "first", "1:1", 5.0, 2, (10.0,),
             (("overall_length", "overall length", 120.0),
              ("overall_width", "overall width", 60.0)), oversized=True),
)


def build_case(case: SpecCase, out_dir: Path) -> Path:
    """Render one case's drawing into ``out_dir`` and return its PNG path."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    image = _BUILDERS[case.case_id](case)
    path = out_dir / "drawing.png"
    image.save(path, format="PNG")
    return path


def build_all(out_root: Path) -> dict[str, Path]:
    """Render every case into ``<out_root>/<case_id>/drawing.png``."""
    return {case.case_id: build_case(case, Path(out_root) / case.case_id)
            for case in CASES}
