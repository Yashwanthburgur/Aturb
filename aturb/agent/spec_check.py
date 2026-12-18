"""Deterministic consistency, dual-read reconciliation, and measured checks."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace

from aturb.agent.spec import DrawingSpec, SpecDimension, SpecUnknown

MAX_HOLE_COUNT = 10_000  # starting default
MAX_HOLE_DIAMETER_MM = 10_000.0  # starting default
MAX_THICKNESS_MM = 500.0  # starting default
ENVELOPE_IDS = (("bbox_x", ("overall_length", "bbox_x"), 0),
                ("bbox_y", ("overall_width", "bbox_y"), 1),
                ("bbox_z", ("overall_height", "bbox_z"), 2))
_CANONICAL_DIM_IDS = frozenset({
    "overall_length", "overall_width", "overall_height", "thickness", "hole_diameter",
    "hole_spacing_x", "hole_spacing_y", "flange_height", "bend_radius"})
_TOKEN_MAP = {
    "dia": "diameter", "diam": "diameter", "diameter": "diameter",
    "hole": "hole", "holes": "hole", "bore": "hole", "len": "length",
    "length": "length", "horizontal": "length", "wid": "width",
    "width": "width", "ht": "height", "height": "height", "vertical": "height",
    "thk": "thickness", "thick": "thickness", "thickness": "thickness",
    "wall": "thickness", "rad": "radius", "radius": "radius",
    "fillet": "radius", "flange": "flange", "bend": "bend",
    "spacing": "spacing", "pitch": "spacing"}
_EXCLUSIVE_CATS = frozenset({"hole", "thickness", "radius", "bend"})


@dataclass(frozen=True)
class SpecIssue:
    code: str
    severity: str
    message: str

    def __post_init__(self) -> None:
        if self.severity not in {"error", "warning"}:
            raise ValueError("spec issue severity must be error or warning")


@dataclass(frozen=True)
class SpecCheckResult:
    name: str
    passed: bool
    expected: str
    actual: str


def check_spec_consistency(
        spec: DrawingSpec, *, chain_tol: float = 0.05) -> tuple[SpecIssue, ...]:
    """Check drawing-internal facts without interpreting modeling methods."""
    issues: list[SpecIssue] = []
    if spec.notes.projection_angle == "unknown":
        issues.append(SpecIssue(
            "PROJECTION_UNKNOWN", "warning",
            "first-angle vs third-angle projection must be confirmed by a human"))
    by_id: dict[str, SpecDimension] = {}
    duplicates: set[str] = set()
    for dim in spec.dimensions:
        if dim.id in by_id:
            duplicates.add(dim.id)
        by_id[dim.id] = dim
    for dim_id in sorted(duplicates):
        issues.append(SpecIssue("DUPLICATE_DIMENSION", "error", f"dimension id {dim_id!r} "
                                "occurs more than once"))
    for chain in spec.chains:
        missing = [item for item in (
            *chain.part_ids, chain.total_id) if item not in by_id]
        if missing:
            issues.append(SpecIssue("CHAIN_MISSING", "error", f"chain {chain.total_id!r} "
                                    f"references missing: {', '.join(missing)}"))
            continue
        total, parts = by_id[chain.total_id], [by_id[item]
                                               for item in chain.part_ids]
        if any(part.unit != total.unit for part in parts):
            issues.append(SpecIssue("CHAIN_UNITS", "error",
                                    f"chain {chain.total_id!r} mixes dimension units"))
            continue
        actual = sum(part.value for part in parts)
        if abs(actual - total.value) > chain_tol:
            issues.append(SpecIssue("CHAIN_MISMATCH", "error",
                                    f"chain {chain.total_id!r}: expected {total.value:g} "
                                    f"{total.unit}, sum is {actual:g} {total.unit}"))
    notes = spec.notes
    if notes.hole_count is not None and not 0 < notes.hole_count <= MAX_HOLE_COUNT:
        issues.append(SpecIssue("HOLE_COUNT", "error",
                      "hole_count must be positive and sane"))
    for diameter in notes.hole_diameters_mm:
        if not 0 < diameter <= MAX_HOLE_DIAMETER_MM:
            issues.append(SpecIssue("HOLE_DIAMETER", "error", f"hole diameter "
                                    f"{diameter:g} mm is not positive and sane"))
    if notes.thickness_mm is not None and not 0 < notes.thickness_mm <= MAX_THICKNESS_MM:
        issues.append(SpecIssue("THICKNESS", "error",
                                "thickness_mm must be greater than 0 and at most 500"))
    for unit in sorted({dim.unit for dim in spec.dimensions} - {"mm", "in", "deg", "count"}):
        issues.append(SpecIssue("UNKNOWN_UNIT", "warning",
                                f"dimension unit {unit!r} is not recognized"))
    linear = {dim.unit for dim in spec.dimensions if dim.unit in {"mm", "in"}}
    if len(linear) > 1 or notes.units not in {"mm", "in", "unknown"}:
        issues.append(SpecIssue("MIXED_LINEAR_UNITS", "warning", "linear drawing units "
                                "are mixed or unknown; confirm the unit convention"))
    return tuple(issues)


def _new_unknown(unknowns: list[SpecUnknown], field: str, question: str) -> None:
    base = "u_" + re.sub(r"[^a-zA-Z0-9_]+", "_", field).strip("_")
    used = {item.id for item in unknowns}
    identifier = base
    suffix = 2
    while identifier in used:
        identifier = f"{base}_{suffix}"
        suffix += 1
    unknowns.append(SpecUnknown(identifier, field, question))


def _reading(dim: SpecDimension | None) -> str:
    return "not read" if dim is None else f"{dim.value:g} {dim.unit}"


def _dim_tokens(dim: SpecDimension) -> set[str]:
    words = re.findall(r"[a-z]+", f"{dim.id} {dim.feature}".lower())
    return {_TOKEN_MAP[w] for w in words if w in _TOKEN_MAP}


def _agreed(base: SpecDimension, other: SpecDimension) -> SpecDimension:
    tolerance = base.tolerance or other.tolerance
    view = base.view if base.view != "unknown" else other.view
    return replace(base, tolerance=tolerance, view=view, confidence="high")


def _pair_renamed_dims(
    rem1: list[SpecDimension], rem2: list[SpecDimension], tol: float,
) -> tuple[list[tuple[SpecDimension, SpecDimension]],
           list[SpecDimension], list[SpecDimension]]:
    pairs: list[tuple[SpecDimension, SpecDimension]] = []
    used1: set[int] = set()
    used2: set[int] = set()
    cands = [(len(_dim_tokens(d1) & _dim_tokens(d2)), i, j)
             for i, d1 in enumerate(rem1) for j, d2 in enumerate(rem2)
             if d1.unit == d2.unit and abs(d1.value - d2.value) <= tol
             and (_dim_tokens(d1) & _dim_tokens(d2))]
    for _, i, j in sorted(cands, key=lambda c: (-c[0], c[1], c[2])):
        if i not in used1 and j not in used2:
            used1.add(i)
            used2.add(j)
            pairs.append((rem1[i], rem2[j]))
    for i, d1 in enumerate(rem1):
        if i in used1:
            continue
        m = [j for j, d2 in enumerate(rem2)
             if j not in used2 and d1.unit == d2.unit
             and abs(d1.value - d2.value) <= tol]
        if len(m) != 1:
            continue
        j = m[0]
        rev = [k for k, d in enumerate(rem1)
               if k not in used1 and d.unit == rem2[j].unit
               and abs(d.value - rem2[j].value) <= tol]
        c1 = _dim_tokens(d1) & _EXCLUSIVE_CATS
        c2 = _dim_tokens(rem2[j]) & _EXCLUSIVE_CATS
        if len(rev) == 1 and (not c1 or not c2 or c1 & c2):
            used1.add(i)
            used2.add(j)
            pairs.append((d1, rem2[j]))
    left1 = [d for i, d in enumerate(rem1) if i not in used1]
    return pairs, left1, [d for j, d in enumerate(rem2) if j not in used2]


def reconcile_specs(
        pass1: DrawingSpec, pass2: DrawingSpec, *, tol: float = 0.05) -> DrawingSpec:
    """Keep agreements and turn every disagreement into an explicit question."""
    first = {dim.id: dim for dim in pass1.dimensions}
    second = {dim.id: dim for dim in pass2.dimensions}
    firsts: dict[str, SpecUnknown] = {}
    for item in (*pass1.unknowns, *pass2.unknowns):
        firsts.setdefault(item.field.strip().lower(), item)
    unknowns = list(firsts.values())
    dimensions: list[SpecDimension] = []
    rem1: list[SpecDimension] = []
    for dim in first.values():
        other = second.get(dim.id)
        if other is None:
            rem1.append(dim)
        elif other.unit == dim.unit and abs(other.value - dim.value) <= tol:
            dimensions.append(_agreed(dim, other))
        else:
            dimensions.append(replace(dim, confidence="low"))
            _new_unknown(unknowns, f"dim:{dim.id}", f"Confirm exact value for {dim.id}: "
                         f"pass 1 read {_reading(dim)}; pass 2 read {_reading(other)}.")
    rem2 = [dim for dim in second.values() if dim.id not in first]
    pairs, unmatched1, unmatched2 = _pair_renamed_dims(rem1, rem2, tol)
    for d1, d2 in pairs:
        canonical = d2.id in _CANONICAL_DIM_IDS and d1.id not in _CANONICAL_DIM_IDS
        base, other = (d2, d1) if canonical else (d1, d2)
        dimensions.append(_agreed(base, other))
    for dim, one, two in ([(d, d, None) for d in unmatched1]
                          + [(d, None, d) for d in unmatched2]):
        dimensions.append(replace(dim, confidence="low"))
        _new_unknown(unknowns, f"dim:{dim.id}", f"Confirm exact value for {dim.id}: "
                     f"pass 1 read {_reading(one)}; pass 2 read {_reading(two)}.")
    note_values = {}
    for field in ("projection_angle", "thickness_mm", "material", "units", "hole_count"):
        one, two = getattr(pass1.notes, field), getattr(pass2.notes, field)
        agrees = one == two or (field == "thickness_mm" and one is not None
                                and two is not None and abs(one - two) <= tol)
        note_values[field] = one if agrees else (
            None if field in {"thickness_mm", "hole_count"} else "unknown")
        if not agrees:
            _new_unknown(unknowns, field, f"Confirm {field}: pass 1 read {one!r}; "
                         f"pass 2 read {two!r}.")
    diameters = pass1.notes.hole_diameters_mm
    if diameters != pass2.notes.hole_diameters_mm:
        _new_unknown(unknowns, "hole_diameters_mm",
                     "Confirm the hole diameters; the two reads differ.")
        diameters = ()
    notes = replace(pass1.notes, **note_values, hole_diameters_mm=diameters)
    chains = tuple(dict.fromkeys((*pass1.chains, *pass2.chains)))
    return DrawingSpec("pending", pass1.source_file or pass2.source_file,
                       pass1.summary, notes, tuple(dimensions), chains,
                       tuple(unknowns), pass1.prompt_version)


def _diameters(report) -> tuple[float, ...] | None:
    values = getattr(report, "hole_diameters_mm", None)
    holes = getattr(report, "holes", None)
    if values is None and holes is not None:
        values = [hole.diameter for hole in holes]
    return None if values is None else tuple(float(value) for value in values)


def verify_against_spec(
        spec: DrawingSpec, report, single_solid: bool, *,
        tol_mm: float = 0.05) -> tuple[SpecCheckResult, ...]:
    """Compare bbox_size X/Y/Z and other facts after inch-to-mm conversion."""
    if spec.status != "confirmed":
        raise ValueError("spec verification requires a confirmed drawing spec")
    results = [SpecCheckResult(
        "single_solid", single_solid is True, "True", str(single_solid))]
    bbox = getattr(report, "bbox_size", ())
    for name, aliases, index in ENVELOPE_IDS:
        dim = next((item for item in spec.dimensions if item.id in aliases), None)
        if dim is None:
            continue
        expected = dim.value * 25.4 if dim.unit == "in" else (
            dim.value if dim.unit == "mm" else None)
        actual = float(bbox[index]) if len(bbox) == 3 else None
        passed = expected is not None and actual is not None and abs(
            actual - expected) <= tol_mm
        results.append(SpecCheckResult(
            f"envelope_{name}", passed, "not measured" if expected is None else f"{expected:g} mm",
            "not measured" if actual is None else f"{actual:g} mm"))
    if spec.notes.hole_count is not None:
        actual = getattr(report, "hole_count", None)
        results.append(SpecCheckResult(
            "hole_count", actual == spec.notes.hole_count, str(
                spec.notes.hole_count),
            "not measured" if actual is None else str(actual)))
    if spec.notes.hole_diameters_mm:
        expected = tuple(sorted(spec.notes.hole_diameters_mm))
        actual = _diameters(report)
        ordered = None if actual is None else tuple(sorted(actual))
        passed = ordered is not None and len(ordered) == len(expected) and all(
            abs(one - two) <= tol_mm for one, two in zip(expected, ordered, strict=True))
        results.append(SpecCheckResult(
            "hole_diameters", passed, ", ".join(f"{v:g}" for v in expected),
            "not measured" if ordered is None else ", ".join(f"{v:g}" for v in ordered)))
    return tuple(results)


def verify_result_manifest(
        spec: DrawingSpec, result_toml_path: Path, *,
        tol_mm: float = 0.05) -> tuple[SpecCheckResult, ...]:
    """Adapt the real result manifest's root or measured mapping to checks."""
    path = Path(result_toml_path)
    path = path / "result.toml" if path.is_dir() else path
    try:
        with path.open("rb") as handle:
            raw = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"invalid result TOML: {exc}") from exc
    measured = {**raw, **raw.get("measured", {})}
    single = measured.get("is_single_solid", False)
    if not isinstance(single, bool):
        raise ValueError("result is_single_solid must be a boolean")
    holes = measured.get("holes", [])
    if not isinstance(holes, list):
        raise ValueError("result holes must be an array")
    diameters = measured.get("hole_diameters_mm")
    diameters = [hole["diameter"]
                 for hole in holes] if diameters is None and holes else diameters
    report = SimpleNamespace(
        bbox_size=tuple(measured.get("bbox_size", ())), hole_count=measured.get("hole_count"),
        hole_diameters_mm=diameters)
    return verify_against_spec(spec, report, single, tol_mm=tol_mm)
