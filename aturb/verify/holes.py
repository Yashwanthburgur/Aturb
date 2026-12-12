"""Find the holes of a part from its exported STEP.

A hole is a cylindrical face whose material lies outside the cylinder, so the
face bounds a void. The evidence is the face normal: it points towards the
cylinder axis when the cylinder is a void and away from the axis when the
cylinder is solid material such as a boss.

A cylindrical face is only a hole candidate when it wraps (nearly) the whole
circle. Sheet-metal bends, corner fillets and open notches are concave
cylindrical faces too, but they span only a fraction of the circle, so the
angular coverage of the coaxial faces that share an axis is merged and a hole
is reported only when the merged coverage reaches MIN_HOLE_COVERAGE_DEG. A
full hole that a STEP writer split into two 180-degree faces is merged back
into one hole.

A hole is through when its axis meets no material anywhere in the part; the
evidence is the intersection of the axis line with the model. The test is
conservative, so a hole whose axis crosses other material is not called
through.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from build123d import Edge, Face, GeomType, Vector

from aturb.verify.cylinders import cylinder_faces
from aturb.verify.step import StepModel

OFF_AXIS_FRACTION = 0.5  # starting default
MIN_HOLE_COVERAGE_DEG = 250.0  # starting default
AXIS_TOL_MM = 1e-4  # starting default
RADIUS_TOL_MM = 1e-4  # starting default
AXIAL_TOL_MM = 1e-4  # starting default
AXIS_PARALLEL_COS = 0.9999  # starting default
_SAMPLES = 32


@dataclass(frozen=True)
class Hole:
    """One hole of a part, described in neutral terms.

    The position is the point on the hole axis at the middle of the hole along
    that axis. ``axis_min`` and ``axis_max`` are the axial extent of the hole.
    """

    diameter: float
    x: float
    y: float
    z: float
    through: bool
    axis_x: float = 0.0
    axis_y: float = 0.0
    axis_z: float = 1.0
    axis_min: float = 0.0
    axis_max: float = 0.0


def find_holes(model: StepModel) -> list[Hole]:
    """Report the holes of the model, sorted by x, then y, then z."""
    candidates = []
    for face in cylinder_faces(model):
        candidate = _candidate(face)
        if candidate is not None:
            candidates.append(candidate)
    holes = []
    for group in _group_coaxial(candidates):
        coverage = merged_angular_coverage(
            [interval for face in group["faces"] for interval in face["intervals"]])
        if coverage < MIN_HOLE_COVERAGE_DEG:
            continue
        holes.append(_hole_from_group(model, group))
    holes.sort(key=lambda hole: (hole.x, hole.y, hole.z))
    return holes


def merged_angular_coverage(intervals: list[tuple[float, float]]) -> float:
    """Return the total angular coverage in degrees of the given intervals.

    Each interval is a ``(start_deg, end_deg)`` pair with ``end_deg >=
    start_deg``; an interval may extend past 360 degrees. The result is the
    size of the union of the intervals on the circle.
    """
    spans = []
    for start, end in intervals:
        span = end - start
        if span <= 0.0:
            continue
        start = math.fmod(start, 360.0)
        if start < 0.0:
            start += 360.0
        if start + span <= 360.0:
            spans.append((start, start + span))
        else:
            spans.append((start, 360.0))
            spans.append((0.0, start + span - 360.0))
    if not spans:
        return 0.0
    spans.sort()
    total = 0.0
    current_start, current_end = spans[0]
    for start, end in spans[1:]:
        if start <= current_end:
            current_end = max(current_end, end)
        else:
            total += current_end - current_start
            current_start, current_end = start, end
    return total + current_end - current_start


def _candidate(face: Face) -> dict | None:
    """Read one cylindrical face as a hole candidate, or None when it is not one."""
    axis = face.axis_of_rotation
    radius = face.radius
    if axis is None or radius is None:
        return None
    direction = _canonical_direction(axis.direction)
    point = _axis_point(axis.position, direction)
    off_axis = _off_axis_point(face, point, direction, radius)
    if off_axis is None:
        return None
    # The normal of a face points away from the material of the solid, so it
    # points towards the axis when the cylinder is a void.
    normal = face.normal_at(off_axis)
    if normal.dot(point - off_axis) <= 0:
        return None
    intervals = _angular_intervals(face, point, direction)
    if not intervals:
        return None
    zmin, zmax = _axial_span(face, point, direction)
    return {"dir": direction, "point": point, "radius": radius,
            "intervals": intervals, "zmin": zmin, "zmax": zmax}


def _canonical_direction(direction: Vector) -> Vector:
    """Return the axis direction with a deterministic sign."""
    ax, ay, az = abs(direction.X), abs(direction.Y), abs(direction.Z)
    if ax >= ay and ax >= az:
        sign = 1.0 if direction.X >= 0 else -1.0
    elif ay >= az:
        sign = 1.0 if direction.Y >= 0 else -1.0
    else:
        sign = 1.0 if direction.Z >= 0 else -1.0
    return direction * sign


def _axis_point(position: Vector, direction: Vector) -> Vector:
    """Return the point on the axis line closest to the origin."""
    return position - direction * position.dot(direction)


def _perp_frame(direction: Vector) -> tuple[Vector, Vector]:
    """Return two unit vectors perpendicular to the axis and to each other."""
    ax, ay, az = abs(direction.X), abs(direction.Y), abs(direction.Z)
    if ax <= ay and ax <= az:
        seed = Vector(1, 0, 0)
    elif ay <= az:
        seed = Vector(0, 1, 0)
    else:
        seed = Vector(0, 0, 1)
    u = direction.cross(seed)
    u = u / u.length
    return u, direction.cross(u)


def _angular_intervals(face: Face, point: Vector,
                       direction: Vector) -> list[tuple[float, float]]:
    """Return the angular interval of each circular edge of the face.

    Each interval is ``(start_deg, end_deg)`` with ``end_deg >= start_deg`` and
    ``start_deg`` normalized into ``[0, 360)``; an interval may extend past
    360 degrees. The two arcs of one cylindrical face span the same range.
    """
    circular = [e for e in face.edges() if e.geom_type == GeomType.CIRCLE]
    if not circular:
        return []
    if any(edge.is_closed for edge in circular):
        return [(0.0, 360.0)]
    u, v = _perp_frame(direction)
    intervals = []
    for edge in circular:
        angles = []
        for index in range(_SAMPLES + 1):
            sample = edge.position_at(index / _SAMPLES)
            offset = sample - point
            angles.append(math.degrees(
                math.atan2(offset.dot(v), offset.dot(u))))
        unwrapped = _unwrap(angles)
        low, high = min(unwrapped), max(unwrapped)
        start = math.fmod(low, 360.0)
        if start < 0.0:
            start += 360.0
        intervals.append((start, start + (high - low)))
    return intervals


def _unwrap(angles: list[float]) -> list[float]:
    """Unwrap a sequence of angles in degrees into a continuous sequence."""
    out = [angles[0]]
    for angle in angles[1:]:
        previous = out[-1]
        delta = angle - previous
        while abs(delta) > 180.0:
            angle -= math.copysign(360.0, delta)
            delta = angle - previous
        out.append(angle)
    return out


def _axial_span(face: Face, point: Vector,
                direction: Vector) -> tuple[float, float]:
    """Return the axial extent of the face along the axis."""
    circular = [e for e in face.edges() if e.geom_type == GeomType.CIRCLE]
    if circular:
        steps = [(e.start_point() - point).dot(direction) for e in circular]
        return min(steps), max(steps)
    box = face.bounding_box()
    corners = [Vector(x, y, z) for x in (box.min.X, box.max.X)
               for y in (box.min.Y, box.max.Y) for z in (box.min.Z, box.max.Z)]
    steps = [(corner - point).dot(direction) for corner in corners]
    return min(steps), max(steps)


def _group_coaxial(candidates: list[dict]) -> list[dict]:
    """Group candidates that share an axis line, a radius and an axial overlap."""
    groups: list[dict] = []
    for candidate in candidates:
        for group in groups:
            if _same_axis(group, candidate):
                group["faces"].append(candidate)
                group["zmin"] = min(group["zmin"], candidate["zmin"])
                group["zmax"] = max(group["zmax"], candidate["zmax"])
                break
        else:
            groups.append({"dir": candidate["dir"], "point": candidate["point"],
                           "radius": candidate["radius"], "zmin": candidate["zmin"],
                           "zmax": candidate["zmax"], "faces": [candidate]})
    return groups


def _same_axis(group: dict, candidate: dict) -> bool:
    if abs(group["dir"].dot(candidate["dir"])) < AXIS_PARALLEL_COS:
        return False
    if (group["point"] - candidate["point"]).length > AXIS_TOL_MM:
        return False
    if abs(group["radius"] - candidate["radius"]) > RADIUS_TOL_MM:
        return False
    return (group["zmin"] <= candidate["zmax"] + AXIAL_TOL_MM
            and candidate["zmin"] <= group["zmax"] + AXIAL_TOL_MM)


def _hole_from_group(model: StepModel, group: dict) -> Hole:
    direction = group["dir"]
    middle = (group["zmin"] + group["zmax"]) / 2.0
    center = group["point"] + direction * middle
    return Hole(diameter=2 * group["radius"], x=center.X, y=center.Y, z=center.Z,
                through=_axis_is_clear(model, group["point"], direction),
                axis_x=direction.X, axis_y=direction.Y, axis_z=direction.Z,
                axis_min=group["zmin"], axis_max=group["zmax"])


def _off_axis_point(face: Face, axis_point: Vector,
                    axis_direction: Vector, radius: float) -> Vector | None:
    """A point on the face that is clearly away from the cylinder axis."""
    for edge in face.edges():
        point = edge.start_point()
        distance = _radial_distance(point, axis_point, axis_direction)
        if distance > radius * OFF_AXIS_FRACTION:
            return point
    return None


def _radial_distance(point: Vector, axis_point: Vector,
                     axis_direction: Vector) -> float:
    """Distance from a point to the cylinder axis line."""
    offset = point - axis_point
    radial = offset - axis_direction * offset.dot(axis_direction)
    return radial.length


def _axis_is_clear(model: StepModel, axis_point: Vector,
                   axis_direction: Vector) -> bool:
    """True when the axis line meets no material in the model."""
    size = model.bbox_size
    span = (size.X ** 2 + size.Y ** 2 + size.Z ** 2) ** 0.5
    line = Edge.make_line(axis_point - axis_direction * span,
                          axis_point + axis_direction * span)
    common = model.shape & line
    if common is None:
        return True
    return not any(edge.length > 0 for edge in common.edges())
