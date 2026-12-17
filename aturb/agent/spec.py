"""Declarative drawing intent, human confirmation, and requirement export."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from pathlib import Path

CONFIDENCE_LEVELS = frozenset({"high", "medium", "low"})
PROJECTION_ANGLES = frozenset({"first", "third", "unknown"})
SPEC_STATUSES = frozenset({"pending", "confirmed"})
VIEWS = frozenset({"front", "top", "right", "iso",
                  "flat", "detail", "unknown"})


def _text(value: object, name: str, *, empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    cleaned = value.strip()
    if not empty and not cleaned:
        raise ValueError(f"{name} must not be empty")
    return cleaned


def _number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


@dataclass(frozen=True)
class SpecDimension:
    id: str
    feature: str
    value: float
    unit: str
    tolerance: str = ""
    view: str = "unknown"
    confidence: str = "medium"

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _text(self.id, "dimension id"))
        object.__setattr__(self, "feature", _text(
            self.feature, "dimension feature"))
        value = _number(self.value, f"dimension {self.id} value")
        if value <= 0:
            raise ValueError(
                f"dimension {self.id} value must be greater than zero")
        object.__setattr__(self, "value", value)
        unit = _text(self.unit, "dimension unit").lower()
        object.__setattr__(self, "unit", unit)
        object.__setattr__(self, "tolerance", _text(
            self.tolerance, "dimension tolerance", empty=True))
        view = _text(self.view, "dimension view").lower()
        if view not in VIEWS:
            raise ValueError(f"dimension view must be one of {sorted(VIEWS)}")
        confidence = _text(self.confidence, "dimension confidence").lower()
        if confidence not in CONFIDENCE_LEVELS:
            raise ValueError(
                "dimension confidence must be high, medium, or low")
        object.__setattr__(self, "view", view)
        object.__setattr__(self, "confidence", confidence)


@dataclass(frozen=True)
class SpecChain:
    total_id: str
    part_ids: tuple[str, ...]
    note: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "total_id", _text(
            self.total_id, "chain total_id"))
        parts = tuple(_text(part, "chain part id") for part in self.part_ids)
        if not parts:
            raise ValueError("a dimension chain must contain part ids")
        object.__setattr__(self, "part_ids", parts)
        object.__setattr__(self, "note", _text(
            self.note, "chain note", empty=True))


@dataclass(frozen=True)
class SpecNotes:
    material: str = "unknown"
    thickness_mm: float | None = None
    units: str = "mm"
    projection_angle: str = "unknown"
    scale: str = "unknown"
    hole_count: int | None = None
    hole_diameters_mm: tuple[float, ...] = ()
    general_notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "material", _text(self.material, "material"))
        object.__setattr__(self, "units", _text(self.units, "units").lower())
        projection = _text(self.projection_angle, "projection_angle").lower()
        if projection not in PROJECTION_ANGLES:
            raise ValueError(
                "projection_angle must be first, third, or unknown")
        object.__setattr__(self, "projection_angle", projection)
        object.__setattr__(self, "scale", _text(self.scale, "scale"))
        if self.thickness_mm is not None:
            object.__setattr__(self, "thickness_mm", _number(
                self.thickness_mm, "thickness_mm"))
        if self.hole_count is not None and (
                isinstance(self.hole_count, bool) or not isinstance(self.hole_count, int)):
            raise ValueError("hole_count must be an integer or None")
        diameters = tuple(_number(value, "hole diameter")
                          for value in self.hole_diameters_mm)
        object.__setattr__(self, "hole_diameters_mm", diameters)
        object.__setattr__(self, "general_notes", tuple(
            _text(note, "general note") for note in self.general_notes))


@dataclass(frozen=True)
class SpecUnknown:
    id: str
    field: str
    question: str
    resolved_answer: str = ""

    def __post_init__(self) -> None:
        for name in ("id", "field", "question"):
            object.__setattr__(self, name, _text(
                getattr(self, name), f"unknown {name}"))
        object.__setattr__(self, "resolved_answer", _text(
            self.resolved_answer, "resolved_answer", empty=True))


@dataclass(frozen=True)
class DrawingSpec:
    status: str
    source_file: str
    summary: str
    notes: SpecNotes
    dimensions: tuple[SpecDimension, ...]
    chains: tuple[SpecChain, ...] = ()
    unknowns: tuple[SpecUnknown, ...] = ()
    prompt_version: str = ""

    def __post_init__(self) -> None:
        if self.status not in SPEC_STATUSES:
            raise ValueError("spec status must be pending or confirmed")
        object.__setattr__(self, "source_file", _text(
            self.source_file, "source_file", empty=True))
        object.__setattr__(self, "summary", _text(self.summary, "summary"))
        if not isinstance(self.notes, SpecNotes):
            raise ValueError("notes must be SpecNotes")
        object.__setattr__(self, "dimensions", tuple(self.dimensions))
        object.__setattr__(self, "chains", tuple(self.chains))
        object.__setattr__(self, "unknowns", tuple(self.unknowns))
        object.__setattr__(self, "prompt_version", _text(
            self.prompt_version, "prompt_version", empty=True))

    @property
    def unresolved_unknowns(self) -> tuple[SpecUnknown, ...]:
        return tuple(item for item in self.unknowns if not item.resolved_answer)


def confirm_spec(
    spec: DrawingSpec,
    *,
    overrides: dict[str, str] | None = None,
    answers: dict[str, str] | None = None,
    allow_unresolved: bool = False,
) -> DrawingSpec:
    """Apply explicit human decisions and return a new confirmed spec."""
    overrides = dict(overrides or {})
    answers = dict(answers or {})
    dimensions = list(spec.dimensions)
    notes = spec.notes
    resolved: dict[str, str] = {}
    for key, raw_value in overrides.items():
        value = str(raw_value).strip()
        if key.startswith("dim:"):
            dim_id = key[4:]
            matches = [index for index, dim in enumerate(
                dimensions) if dim.id == dim_id]
            if not matches:
                raise ValueError(
                    f"cannot override missing dimension {dim_id!r}")
            dimensions[matches[0]] = replace(
                dimensions[matches[0]], value=float(value))
            resolved[key] = resolved[dim_id] = f"set to {value}"
        elif key in {"projection_angle", "material", "thickness_mm", "units", "scale"}:
            parsed = float(value) if key == "thickness_mm" else value
            notes = replace(notes, **{key: parsed})
            resolved[key] = f"set to {value}"
        else:
            raise ValueError(f"unsupported spec override {key!r}")
    by_id = {item.id: item for item in spec.unknowns}
    for unknown_id, answer in answers.items():
        if unknown_id not in by_id:
            raise ValueError(f"cannot answer missing unknown {unknown_id!r}")
        if not str(answer).strip():
            raise ValueError(f"answer for {unknown_id!r} must not be empty")
        resolved[unknown_id] = str(answer).strip()
    unknowns = tuple(replace(
        item, resolved_answer=resolved.get(item.id, resolved.get(
            item.field, item.resolved_answer))) for item in spec.unknowns)
    confirmed = replace(spec, status="confirmed", notes=notes,
                        dimensions=tuple(dimensions), unknowns=unknowns)
    if not allow_unresolved and confirmed.unresolved_unknowns:
        names = ", ".join(item.id for item in confirmed.unresolved_unknowns)
        raise ValueError(
            f"confirmation blocked by unresolved unknowns: {names}")
    if not allow_unresolved and confirmed.notes.projection_angle == "unknown":
        raise ValueError(
            "confirmation blocked: projection_angle must be first or third")
    return confirmed


def spec_to_requirement(spec: DrawingSpec) -> str:
    """Export confirmed declarative intent, never modeling instructions."""
    if spec.status != "confirmed":
        raise ValueError(
            "an unconfirmed drawing spec cannot become a requirement")
    from aturb.agent.spec_io import render_spec_requirement
    return render_spec_requirement(spec)


def save_spec(spec: DrawingSpec, out_dir: Path) -> tuple[Path, Path]:
    from aturb.agent.spec_io import save_spec as implementation
    return implementation(spec, out_dir)


def load_spec(path: Path) -> DrawingSpec:
    from aturb.agent.spec_io import load_spec as implementation
    return implementation(path)


def render_spec_markdown(spec: DrawingSpec) -> str:
    from aturb.agent.spec_io import render_spec_markdown as implementation
    return implementation(spec)
