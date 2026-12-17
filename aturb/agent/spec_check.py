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
        issues.append(SpecIssue("DUPLICATE_DIMENSION", "error",
                                f"dimension id {dim_id!r} occurs more than once"))
    for chain in spec.chains:
        missing = [item for item in (
            *chain.part_ids, chain.total_id) if item not in by_id]
        if missing:
            issues.append(SpecIssue(
                "CHAIN_MISSING", "error",
                f"chain {chain.total_id!r} references missing: {', '.join(missing)}"))
            continue
        total = by_id[chain.total_id]
        parts = [by_id[item] for item in chain.part_ids]
        if any(part.unit != total.unit for part in parts):
            issues.append(SpecIssue("CHAIN_UNITS", "error",
                                    f"chain {chain.total_id!r} mixes dimension units"))
            continue
        actual = sum(part.value for part in parts)
        if abs(actual - total.value) > chain_tol:
            issues.append(SpecIssue(
                "CHAIN_MISMATCH", "error", f"chain {chain.total_id!r}: expected "
                f"{total.value:g} {total.unit}, sum is {actual:g} {total.unit}"))
    notes = spec.notes
    if notes.hole_count is not None and not 0 < notes.hole_count <= MAX_HOLE_COUNT:
        issues.append(SpecIssue("HOLE_COUNT", "error",
                      "hole_count must be positive and sane"))
    for diameter in notes.hole_diameters_mm:
        if not 0 < diameter <= MAX_HOLE_DIAMETER_MM:
            issues.append(SpecIssue("HOLE_DIAMETER", "error",
                                    f"hole diameter {diameter:g} mm is not positive and sane"))
    if notes.thickness_mm is not None and not 0 < notes.thickness_mm <= MAX_THICKNESS_MM:
        issues.append(SpecIssue("THICKNESS", "error",
                                "thickness_mm must be greater than 0 and at most 500"))
    allowed = {"mm", "in", "deg", "count"}
    for unit in sorted({dim.unit for dim in spec.dimensions} - allowed):
        issues.append(SpecIssue("UNKNOWN_UNIT", "warning",
                                f"dimension unit {unit!r} is not recognized"))
    linear = {dim.unit for dim in spec.dimensions if dim.unit in {"mm", "in"}}
    if len(linear) > 1 or notes.units not in {"mm", "in", "unknown"}:
        issues.append(SpecIssue(
            "MIXED_LINEAR_UNITS", "warning",
            "linear drawing units are mixed or unknown; confirm the unit convention"))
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


def reconcile_specs(
        pass1: DrawingSpec, pass2: DrawingSpec, *, tol: float = 0.05) -> DrawingSpec:
    """Keep agreements and turn every disagreement into an explicit question."""
    first = {dim.id: dim for dim in pass1.dimensions}
    second = {dim.id: dim for dim in pass2.dimensions}
    order = list(first) + [item for item in second if item not in first]
    unknowns = list(pass1.unknowns)
    unknowns.extend(item for item in pass2.unknowns
                    if item.id not in {known.id for known in unknowns})
    dimensions: list[SpecDimension] = []
    for dim_id in order:
        one, two = first.get(dim_id), second.get(dim_id)
        agrees = (one is not None and two is not None and one.unit == two.unit
                  and abs(one.value - two.value) <= tol)
        chosen = one or two
        assert chosen is not None
        dimensions.append(
            replace(chosen, confidence="high" if agrees else "low"))
        if not agrees:
            _new_unknown(unknowns, f"dim:{dim_id}", f"Confirm exact value for {dim_id}: "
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
    if pass1.notes.hole_diameters_mm != pass2.notes.hole_diameters_mm:
        _new_unknown(unknowns, "hole_diameters_mm",
                     "Confirm the hole diameters; the two reads differ.")
    notes = replace(pass1.notes, **note_values, hole_diameters_mm=(
        pass1.notes.hole_diameters_mm if pass1.notes.hole_diameters_mm ==
        pass2.notes.hole_diameters_mm else ()))
    chains = tuple(dict.fromkeys((*pass1.chains, *pass2.chains)))
    return DrawingSpec("pending", pass1.source_file or pass2.source_file,
                       pass1.summary, notes, tuple(
                           dimensions), chains, tuple(unknowns),
                       pass1.prompt_version)


def _diameters(report) -> tuple[float, ...] | None:
    values = getattr(report, "hole_diameters_mm", None)
    if values is None:
        holes = getattr(report, "holes", None)
        values = None if holes is None else [hole.diameter for hole in holes]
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
            "hole_count", actual == spec.notes.hole_count,
            str(spec.notes.hole_count), "not measured" if actual is None else str(actual)))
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
    if path.is_dir():
        path = path / "result.toml"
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
    if diameters is None and holes:
        diameters = [hole["diameter"] for hole in holes]
    report = SimpleNamespace(
        bbox_size=tuple(measured.get("bbox_size", ())),
        hole_count=measured.get("hole_count"), hole_diameters_mm=diameters)
    return verify_against_spec(spec, report, single, tol_mm=tol_mm)
