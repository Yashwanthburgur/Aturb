"""Headless native SheetMetal construction, selection, unfold, and DXF helpers.

No CAD module is imported at module import time: offline tools can use the
validation and analytical helpers with ordinary CPython. Geometry functions
require FreeCAD and the SheetMetal addon, but never import FreeCADGui or Qt.
"""

from __future__ import annotations

import importlib.util
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

DEFAULT_K_FACTOR = 0.40  # starting default
DEFAULT_BEND_RADIUS_MM = 2.0  # starting default
DEFAULT_RELIEF_WIDTH_MM = 1.0  # starting default
DEFAULT_RELIEF_DEPTH_MM = 1.0  # starting default
DEFAULT_BEND_ANGLE_DEG = 90.0  # starting default
DEFAULT_EDGE_TOLERANCE_MM = 0.5  # starting default
DEFAULT_LENGTH_SPEC = "Outer Sharp"  # starting default

_REQUIRED_MODULES = ("FreeCAD", "SheetMetalCmd",
                     "SheetMetalUnfoldCmd", "importDXF")
_UNAVAILABLE = (
    "Headless SheetMetal requires FreeCAD and the SheetMetal addon. Install "
    "FreeCAD and clone https://github.com/shaise/FreeCAD_SheetMetal into the "
    "FreeCAD Mod/SheetMetal directory, then run with freecadcmd.exe."
)


@dataclass(frozen=True)
class FlatPatternResult:
    """Measured flat blank dimensions and the headless export provenance."""

    flat_length_mm: float
    flat_width_mm: float
    thickness_mm: float
    bend_count: int
    dxf_path: str | None
    method: str


class SheetMetalUnavailableError(RuntimeError):
    """Raised with installation guidance when the headless addon is unavailable."""


def is_sheetmetal_available() -> bool:
    """Return whether the required headless modules can be located safely."""
    try:
        return all(importlib.util.find_spec(name) is not None
                   for name in _REQUIRED_MODULES)
    except (ImportError, ModuleNotFoundError, AttributeError, ValueError):
        return False


def has_sheetmetal_features(doc) -> bool:
    """Return whether the document holds a native SheetMetal feature proxy."""
    for obj in doc.Objects:
        proxy = getattr(obj, "Proxy", None)
        if proxy is None:
            continue
        proxy_type = type(proxy)
        if (proxy_type.__name__ in {"SMBendWall", "SMBaseShape"}
                or proxy_type.__module__ == "SheetMetalCmd"):
            return True
    return False


def _require_available() -> None:
    if not is_sheetmetal_available():
        raise SheetMetalUnavailableError(_UNAVAILABLE)


def _finite_number(value: float, label: str) -> float:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value)):
        raise ValueError(f"{label} must be a finite number, got {value!r}")
    return float(value)


def _positive(value: float, label: str) -> float:
    number = _finite_number(value, label)
    if number <= 0.0:
        raise ValueError(f"{label} must be positive, got {value!r}")
    return number


def validate_bend_params(
    thickness_mm: float, bend_radius_mm: float, angle_deg: float,
    length_mm: float | None = None, k_factor: float = DEFAULT_K_FACTOR,
) -> None:
    """Validate sheet, bend, flange, and K-factor inputs, rejecting booleans.

    ``length_mm`` is optional: the bend allowance and the unfold have no
    flange length, so it is validated only when a length is given.
    """
    _positive(thickness_mm, "thickness_mm")
    _positive(bend_radius_mm, "bend_radius_mm")
    if length_mm is not None:
        _positive(length_mm, "length_mm")
    angle = _finite_number(angle_deg, "angle_deg")
    if not 0.0 < abs(angle) < 180.0:
        raise ValueError(
            "angle_deg must have an absolute value between 0 and 180")
    k_value = _finite_number(k_factor, "k_factor")
    if not 0.0 < k_value < 1.0:
        raise ValueError("k_factor must be between 0 and 1")


def analytical_bend_allowance(angle_deg: float, bend_radius_mm: float,
                              thickness_mm: float,
                              k_factor: float = DEFAULT_K_FACTOR) -> float:
    """Return the neutral-axis bend allowance in millimetres."""
    validate_bend_params(thickness_mm, bend_radius_mm, angle_deg,
                         k_factor=k_factor)
    return ((math.pi / 180.0) * abs(float(angle_deg))
            * (float(bend_radius_mm) + float(k_factor) * float(thickness_mm)))


def _validate_single_solid(obj, label: str) -> None:
    shape = obj.Shape
    if shape.isNull() or not shape.isValid() or len(shape.Solids) != 1:
        raise RuntimeError(f"{label} did not produce one valid solid")


def _sheet_thickness(obj) -> float:
    """Return the sheet thickness of a base object from its bounding box."""
    try:
        box = obj.Shape.BoundBox
        return min(box.XLength, box.YLength, box.ZLength)
    except Exception:
        return DEFAULT_BEND_RADIUS_MM  # starting default


def make_base_plate(doc, length_mm: float, width_mm: float,
                    thickness_mm: float, *, name: str = "BasePlate"):
    """Create a planar sheet solid on XY and return it.

    The exact bounds are ``[0, length_mm] x [0, width_mm] x [0, thickness_mm]``.
    Thus the top bend edges at the two X ends have midpoints ``(0, W/2, t)``
    and ``(L, W/2, t)``; no topological edge index needs to be guessed.
    """
    _require_available()
    _positive(length_mm, "length_mm")
    _positive(width_mm, "width_mm")
    _positive(thickness_mm, "thickness_mm")
    plate = doc.addObject("Part::Box", name)
    plate.Length = length_mm
    plate.Width = width_mm
    plate.Height = thickness_mm
    doc.recompute()
    _validate_single_solid(plate, name)
    return plate


def _edge_center(edge) -> tuple[float, float, float]:
    center = edge.CenterOfMass
    return (center.x, center.y, center.z)


def find_edge_by_midpoint(obj, target_xyz: tuple[float, float, float], *,
                          tol_mm: float = DEFAULT_EDGE_TOLERANCE_MM) -> str:
    """Return the unique edge whose centre of mass is near ``target_xyz``."""
    _positive(tol_mm, "tol_mm")
    candidates = []
    for index, edge in enumerate(obj.Shape.Edges):
        center = _edge_center(edge)
        distance = math.dist(center, target_xyz)
        candidates.append((distance, index, center))
    if not candidates:
        raise ValueError("no edges are available for midpoint selection")
    matches = [item for item in candidates if item[0] <= tol_mm]
    if len(matches) == 1:
        return f"Edge{matches[0][1] + 1}"
    distance, index, center = min(candidates)
    hint = f"nearest Edge{index + 1} at {center}, distance {distance:.3f} mm"
    if len(matches) > 1:
        raise ValueError(
            f"edge midpoint is not unique within {tol_mm} mm; {hint}")
    raise ValueError(
        f"no edge midpoint within {tol_mm} mm of {target_xyz}; {hint}")


def find_edge_by_predicate(obj, predicate: Callable[[object], bool]) -> str:
    """Return the unique ``EdgeN`` for which ``predicate(edge)`` is true."""
    matches = [f"Edge{index + 1}"
               for index, edge in enumerate(obj.Shape.Edges) if predicate(edge)]
    if len(matches) != 1:
        raise ValueError(
            f"edge predicate must match exactly one edge; matched {matches}")
    return matches[0]


def find_largest_planar_face(obj) -> str:
    """Return the largest planar face, breaking equal-area ties by face order."""
    candidates = [(index, face) for index, face in enumerate(obj.Shape.Faces)
                  if face.Surface.isPlanar()]
    if not candidates:
        raise ValueError("no planar face is available for unfolding")
    index, _ = min(candidates, key=lambda item: (-item[1].Area, item[0]))
    return f"Face{index + 1}"


def add_flange(
    doc, base_obj, edge_name: str, length_mm: float, *,
    angle_deg: float = DEFAULT_BEND_ANGLE_DEG,
    radius_mm: float = DEFAULT_BEND_RADIUS_MM, invert: bool = False,
    relief_width_mm: float = DEFAULT_RELIEF_WIDTH_MM,
    relief_depth_mm: float = DEFAULT_RELIEF_DEPTH_MM, name: str = "Bend",
):
    """Attach a native SheetMetal wall bend to ``base_obj`` and return it.

    ``length_mm`` uses the explicit Outer Sharp convention: at 90 degrees it
    is the outside mould-line flange height, including the bend region.
    """
    _require_available()
    validate_bend_params(_sheet_thickness(base_obj),
                         radius_mm, angle_deg, length_mm)
    _positive(relief_width_mm, "relief_width_mm")
    _positive(relief_depth_mm, "relief_depth_mm")
    from SheetMetalCmd import SMBendWall

    bend = doc.addObject("Part::FeaturePython", name)
    SMBendWall(bend, base_obj, [edge_name])
    bend.length = length_mm
    bend.angle = angle_deg
    bend.radius = radius_mm
    bend.invert = invert
    bend.reliefw = relief_width_mm
    bend.reliefd = relief_depth_mm
    bend.LengthSpec = DEFAULT_LENGTH_SPEC
    doc.recompute()
    _validate_single_solid(bend, name)
    return bend


def _bend_count(obj) -> int:
    count = 0
    current = obj
    visited = set()
    while current is not None and current.Name not in visited:
        visited.add(current.Name)
        if all(hasattr(current, prop)
               for prop in ("baseObject", "kfactor", "length")):
            count += 1
            current = current.baseObject[0]
        else:
            break
    return count


def unfold_part(doc, obj, *, face_name: str | None = None,
                k_factor: float = DEFAULT_K_FACTOR,
                dxf_path: Path | None = None) -> FlatPatternResult:
    """Unfold with the V1 unfolder, measure the blank, and optionally export DXF."""
    _require_available()
    validate_bend_params(_sheet_thickness(obj), DEFAULT_BEND_RADIUS_MM,
                         DEFAULT_BEND_ANGLE_DEG, k_factor=k_factor)
    from SheetMetalUnfoldCmd import SMUnfold

    selected_face = face_name or find_largest_planar_face(obj)
    unfold = doc.addObject("Part::FeaturePython", "Unfold")
    SMUnfold(unfold, obj, [selected_face])
    unfold.KFactor = k_factor
    unfold.KFactorStandard = "ansi"
    unfold.GenerateSketch = True
    doc.recompute()
    _validate_single_solid(unfold, "Unfold")

    dimensions = sorted((unfold.Shape.BoundBox.XLength,
                         unfold.Shape.BoundBox.YLength,
                         unfold.Shape.BoundBox.ZLength))
    exported = None
    if dxf_path is not None:
        import importDXF

        path = Path(dxf_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        sketches = [doc.getObject(name)
                    for name in (unfold.UnfoldSketches or [])]
        sketches = [sketch for sketch in sketches if sketch is not None]
        importDXF.export(sketches or [unfold], str(path))
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError("SheetMetal DXF export produced no file")
        exported = str(path)
    return FlatPatternResult(
        flat_length_mm=dimensions[2], flat_width_mm=dimensions[1],
        thickness_mm=dimensions[0], bend_count=_bend_count(obj),
        dxf_path=exported, method="SheetMetal V1")
