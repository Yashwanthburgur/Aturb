"""CAD-agnostic descriptors of the FreeCAD selection (ADR-0024).

The panel describes what the user selected with measured geometry only:
dimensions, normals, axes, centers, areas and lengths. It never emits a
topological name such as ``Face12`` or an internal object name, so the
model reasons about geometry and never about names. The module is pure
Python: nothing from ``aturb/``, ``clients/viewer/``, PySide or FreeCAD
is imported at module level, so the tests run without CAD.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from math import sqrt
from typing import Any

CONTEXT_HEADER = "Selected geometry context (measured descriptors):"


@dataclass(frozen=True)
class SelectedFeature:
    """One measured descriptor: a kind, a summary line and its metrics."""

    kind: str
    summary: str
    metrics: dict[str, Any]


def _vec3(obj: Any) -> tuple[float, float, float] | None:
    """Return (x, y, z) rounded to 3 decimals, or None when not a vector."""
    if obj is None:
        return None
    for names in (("x", "y", "z"), ("X", "Y", "Z")):
        values = [getattr(obj, name, None) for name in names]
        if None not in values:
            return _rounded(values)
    try:
        seq = list(obj)
    except TypeError:
        return None
    return _rounded(seq) if len(seq) == 3 else None


def _rounded(values: Any) -> tuple[float, float, float] | None:
    try:
        return (round(float(values[0]), 3), round(float(values[1]), 3),
                round(float(values[2]), 3))
    except (TypeError, ValueError, IndexError):
        return None


def _unit3(obj: Any) -> tuple[float, float, float] | None:
    """Return the unit vector of one vector-like object, or None."""
    vec = _vec3(obj)
    if vec is None:
        return None
    length = sqrt(vec[0] * vec[0] + vec[1] * vec[1] + vec[2] * vec[2])
    if length <= 0.0:
        return None
    return (round(vec[0] / length, 3), round(vec[1] / length, 3),
            round(vec[2] / length, 3))


def _number(value: Any) -> float | None:
    """Return the value as a float rounded to 3 decimals, or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(float(value), 3)


def _type_name(obj: Any) -> str:
    """Return a lowercased type label from the class name and the TypeId."""
    if obj is None:
        return ""
    type_id = getattr(obj, "TypeId", "")
    return f"{type(obj).__name__} {type_id if isinstance(type_id, str) else ''}".lower()


def _put(metrics: dict[str, Any], key: str, value: Any) -> None:
    """Store one metric when its value is present."""
    if value is not None:
        metrics[key] = value


def _summary(label: str, metrics: dict[str, Any]) -> str:
    """Return one readable line for a kind and its measured metrics."""
    if not metrics:
        return label

    def fmt(value: Any) -> str:
        if isinstance(value, tuple):
            return f"({', '.join(fmt(item) for item in value)})"
        return str(value)

    fields = ", ".join(f"{name}={fmt(value)}" for name,
                       value in metrics.items())
    return f"{label}, {fields}"


def describe_subobject(subobj: Any) -> SelectedFeature | None:
    """Describe one sub-object with measured geometry; names are never read."""
    shape_type = getattr(subobj, "ShapeType", "")
    if shape_type == "Face" or hasattr(subobj, "Surface"):
        return _describe_face(subobj)
    if shape_type == "Edge" or hasattr(subobj, "Curve"):
        return _describe_edge(subobj)
    if shape_type == "Vertex" or hasattr(subobj, "Point"):
        return _describe_vertex(subobj)
    return None


def _describe_face(subobj: Any) -> SelectedFeature:
    """Describe a face as planar, cylindrical or generic, with measurements."""
    surface = getattr(subobj, "Surface", None)
    name = _type_name(surface)
    metrics: dict[str, Any] = {}
    if "plane" in name:
        normal = _unit3(getattr(surface, "Axis", None))
        if normal is None:
            normal_at = getattr(subobj, "normalAt", None)
            if callable(normal_at):
                try:
                    normal = _unit3(normal_at(0, 0))
                except Exception:
                    normal = None
        _put(metrics, "normal", normal)
    if "cylinder" in name:
        radius = _number(getattr(surface, "Radius", None))
        _put(metrics, "diameter_mm",
             None if radius is None else round(2.0 * radius, 3))
        _put(metrics, "axis", _unit3(getattr(surface, "Axis", None)))
        _put(metrics, "center", _vec3(getattr(surface, "Center", None))
             or _vec3(getattr(subobj, "CenterOfMass", None)))
    else:
        _put(metrics, "center", _vec3(getattr(subobj, "CenterOfMass", None))
             or _vec3(getattr(getattr(subobj, "BoundBox", None),
                              "Center", None)))
    _put(metrics, "area_mm2", _number(getattr(subobj, "Area", None)))
    kind = ("planar_face" if "plane" in name
            else "cylindrical_face" if "cylinder" in name else "face")
    return SelectedFeature(kind, _summary(kind.replace("_", " "), metrics),
                           metrics)


def _describe_edge(subobj: Any) -> SelectedFeature:
    """Describe an edge as circular, linear or generic, with measurements."""
    curve = getattr(subobj, "Curve", None)
    name = _type_name(curve)
    radius = _number(getattr(curve, "Radius", None))
    metrics: dict[str, Any] = {}
    if "circle" in name or ("arc" in name and radius is not None):
        _put(metrics, "diameter_mm",
             None if radius is None else round(2.0 * radius, 3))
        _put(metrics, "center", _vec3(getattr(curve, "Center", None)))
        _put(metrics, "axis", _unit3(getattr(curve, "Axis", None)))
        return SelectedFeature("circular_edge",
                               _summary("circular edge", metrics), metrics)
    _put(metrics, "length_mm", _number(getattr(subobj, "Length", None)))
    if "line" in name:
        midpoint, direction = _endpoints_geometry(subobj)
        _put(metrics, "midpoint",
             _vec3(getattr(subobj, "CenterOfMass", None)) or midpoint)
        _put(metrics, "direction",
             _unit3(getattr(curve, "Direction", None)) or direction)
        return SelectedFeature("linear_edge",
                               _summary("linear edge", metrics), metrics)
    _put(metrics, "center", _vec3(getattr(subobj, "CenterOfMass", None)))
    return SelectedFeature("edge", _summary("edge", metrics), metrics)


def _endpoints_geometry(subobj: Any) -> tuple[
        tuple[float, float, float] | None, tuple[float, float, float] | None]:
    """Return the midpoint and the unit direction of the edge endpoints."""
    midpoint = direction = None
    vertexes = getattr(subobj, "Vertexes", None)
    if vertexes and len(vertexes) >= 2:
        first = _vec3(getattr(vertexes[0], "Point", None))
        last = _vec3(getattr(vertexes[-1], "Point", None))
        if first is not None and last is not None:
            midpoint = (round((first[0] + last[0]) / 2.0, 3),
                        round((first[1] + last[1]) / 2.0, 3),
                        round((first[2] + last[2]) / 2.0, 3))
            direction = _unit3((last[0] - first[0], last[1] - first[1],
                                last[2] - first[2]))
    return midpoint, direction


def _describe_vertex(subobj: Any) -> SelectedFeature:
    """Describe a vertex with its measured position."""
    metrics: dict[str, Any] = {}
    _put(metrics, "position", _vec3(getattr(subobj, "Point", subobj)))
    return SelectedFeature("vertex", _summary("vertex", metrics), metrics)


def collect_selection_descriptors(
        selection_ex: Iterable[Any]) -> tuple[SelectedFeature, ...]:
    """Describe every sub-object of a selection, deduplicated by summary.

    Only the ``SubObjects`` of every entry are read; the topological and
    object names of an entry are never touched.
    """
    features: list[SelectedFeature] = []
    seen: set[str] = set()
    for item in selection_ex:
        for subobj in getattr(item, "SubObjects", ()) or ():
            feature = describe_subobject(subobj)
            if feature is None or feature.summary in seen:
                continue
            seen.add(feature.summary)
            features.append(feature)
    return tuple(features)


def format_selection_context(features: Sequence[SelectedFeature]) -> str:
    """Return the measured-geometry context block, or '' without features."""
    if not features:
        return ""
    lines = [CONTEXT_HEADER]
    lines.extend(f"- {feature.summary}" for feature in features)
    return "\n".join(lines)


def attach_selection_context(instruction: str,
                             features: Sequence[SelectedFeature]) -> str:
    """Append the measured-geometry context to an instruction."""
    text = instruction.strip()
    block = format_selection_context(features)
    if not block:
        return text
    return f"{text}\n\n{block}"


def capture_active_selection() -> tuple[SelectedFeature, ...]:
    """Return the descriptors of the live selection, or () outside FreeCAD."""
    try:
        import FreeCADGui
    except Exception:
        return ()
    try:
        selection = FreeCADGui.Selection.getSelectionEx()
    except Exception:
        return ()
    return collect_selection_descriptors(selection)
