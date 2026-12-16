"""Deterministic, CAD-neutral planted-error benchmark for the visual critic.

Every case is a synthetic STEP file built with build123d in seconds, offline.
The cases are deliberately simple so the critic's job is unambiguous: a clean
control matches its requirement, a planted-error case violates it in one
clear geometric way. Nothing here names a CAD system.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from build123d import Box, Cylinder, Location, export_step, fillet


@dataclass(frozen=True)
class CriticCase:
    """One benchmark case: a requirement and the shape that answers it."""

    case_id: str
    kind: str  # "clean" or "planted"
    planted_severity: str  # "high", "medium" or "" for clean controls
    requirement: str
    expected_finding: str


def _plate_with_holes(holes: bool = True):
    plate = Box(80, 40, 6)
    if holes:
        for x in (-30.0, 30.0):
            for y in (-10.0, 10.0):
                plate = plate - Cylinder(3, 6).locate(Location((x, y, 0)))
    return plate


def _u_channel(wrong_axis: bool = False, one_down: bool = False,
               holes_on_flange: bool = False):
    base = Box(80, 40, 2)
    if wrong_axis:
        for y in (-20.0, 20.0):
            base = base + Box(80, 2, 25).locate(Location((0, y, 13.5)))
    else:
        base = base + Box(2, 40, 25).locate(Location((40, 0, 13.5)))
        z = -13.5 if one_down else 13.5
        base = base + Box(2, 40, 25).locate(Location((-40, 0, z)))
    if holes_on_flange:
        for y in (-10.0, 10.0):
            hole = Cylinder(3, 4).moved(Location((40, y, 13.5), (0, 90, 0)))
            base = base - hole
    else:
        for x in (-20.0, 20.0):
            base = base - Cylinder(3, 2).locate(Location((x, 0, 0)))
    return base


def _l_bracket(with_fillet: bool = True):
    base = Box(60, 40, 4)
    flange = Box(4, 40, 20).locate(Location((-30, 0, 12)))
    bracket = base + flange
    if with_fillet:
        top = [e for e in bracket.edges()
               if abs(e.center().Z - 22) < 0.01 and abs(e.center().X + 32) < 0.01]
        if top:
            bracket = fillet(top, 2)
    return bracket


def _block():
    return Box(60, 40, 10)


_BUILDERS = {
    "clean_plate_holes": lambda: _plate_with_holes(True),
    "clean_u_channel_40mm_ends": lambda: _u_channel(),
    "clean_l_bracket_fillet": lambda: _l_bracket(True),
    "err_u_channel_wrong_axis": lambda: _u_channel(wrong_axis=True),
    "err_u_channel_flanges_down": lambda: _u_channel(one_down=True),
    "err_holes_wrong_face": lambda: _u_channel(holes_on_flange=True),
    "err_missing_holes": lambda: _plate_with_holes(False),
    "err_missing_fillets": _block,
}

CASES: tuple[CriticCase, ...] = (
    CriticCase(
        "clean_plate_holes", "clean", "",
        "80 x 40 x 6 mm plate with four 6 mm diameter corner through-holes.",
        ""),
    CriticCase(
        "clean_u_channel_40mm_ends", "clean", "",
        "80 x 40 x 2 mm base plate with two 25 mm upward flanges on the "
        "opposite 40 mm ends and two 6 mm diameter base holes.",
        ""),
    CriticCase(
        "clean_l_bracket_fillet", "clean", "",
        "60 x 40 x 4 mm L-bracket with a 20 mm flange and a 2 mm fillet on "
        "the top outer corner of the flange.",
        ""),
    CriticCase(
        "err_u_channel_wrong_axis", "planted", "high",
        "80 x 40 x 2 mm base plate with two 25 mm upward flanges on the "
        "opposite 40 mm ends and two 6 mm diameter base holes.",
        "flanges are on the 80 mm long sides instead of the 40 mm ends"),
    CriticCase(
        "err_u_channel_flanges_down", "planted", "high",
        "80 x 40 x 2 mm base plate with two 25 mm upward flanges on the "
        "opposite 40 mm ends and two 6 mm diameter base holes.",
        "one flange bends downward instead of upward"),
    CriticCase(
        "err_holes_wrong_face", "planted", "high",
        "80 x 40 x 2 mm base plate with two 25 mm upward flanges on the "
        "opposite 40 mm ends and two 6 mm diameter base holes.",
        "holes are on a vertical flange instead of the base plate"),
    CriticCase(
        "err_missing_holes", "planted", "high",
        "80 x 40 x 6 mm plate with four 6 mm diameter corner through-holes.",
        "the plate has zero holes instead of four"),
    CriticCase(
        "err_missing_fillets", "planted", "medium",
        "60 x 40 x 10 mm block with large 12 mm corner fillets on all four "
        "vertical edges.",
        "the block has sharp 90 degree corners instead of fillets"),
)


def build_case(case: CriticCase, out_dir: Path) -> Path:
    """Build one case's STEP file into ``out_dir`` and return its path."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    shape = _BUILDERS[case.case_id]()
    path = out_dir / "part.step"
    export_step(shape, str(path))
    return path


def build_all(out_root: Path) -> dict[str, Path]:
    """Build every case into ``<out_root>/<case_id>/part.step``."""
    return {case.case_id: build_case(case, Path(out_root) / case.case_id)
            for case in CASES}
