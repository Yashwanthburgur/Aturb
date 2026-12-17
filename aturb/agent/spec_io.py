"""Validated TOML persistence and Markdown rendering for drawing specs."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from aturb.agent.record import toml_string
from aturb.workspace.io import atomic_write_text

if TYPE_CHECKING:
    from aturb.agent.spec import DrawingSpec


def _strings(values) -> str:
    return "[" + ", ".join(toml_string(str(value)) for value in values) + "]"


def _numbers(values) -> str:
    return "[" + ", ".join(repr(float(value)) for value in values) + "]"


def _toml(spec: DrawingSpec) -> str:
    notes = spec.notes
    lines = [f"status = {toml_string(spec.status)}",
             f"source_file = {toml_string(spec.source_file)}",
             f"summary = {toml_string(spec.summary)}",
             f"prompt_version = {toml_string(spec.prompt_version)}", "", "[notes]",
             f"material = {toml_string(notes.material)}"]
    if notes.thickness_mm is not None:
        lines.append(f"thickness_mm = {notes.thickness_mm!r}")
    lines.extend([f"units = {toml_string(notes.units)}",
                  f"projection_angle = {toml_string(notes.projection_angle)}",
                  f"scale = {toml_string(notes.scale)}"])
    if notes.hole_count is not None:
        lines.append(f"hole_count = {notes.hole_count}")
    lines.extend([f"hole_diameters_mm = {_numbers(notes.hole_diameters_mm)}",
                  f"general_notes = {_strings(notes.general_notes)}"])
    for dim in spec.dimensions:
        lines.extend(["", "[[dimensions]]", f"id = {toml_string(dim.id)}",
                      f"feature = {toml_string(dim.feature)}", f"value = {dim.value!r}",
                      f"unit = {toml_string(dim.unit)}",
                      f"tolerance = {toml_string(dim.tolerance)}",
                      f"view = {toml_string(dim.view)}",
                      f"confidence = {toml_string(dim.confidence)}"])
    for chain in spec.chains:
        lines.extend(["", "[[chains]]", f"total_id = {toml_string(chain.total_id)}",
                      f"part_ids = {_strings(chain.part_ids)}",
                      f"note = {toml_string(chain.note)}"])
    for item in spec.unknowns:
        lines.extend(["", "[[unknowns]]", f"id = {toml_string(item.id)}",
                      f"field = {toml_string(item.field)}",
                      f"question = {toml_string(item.question)}",
                      f"resolved_answer = {toml_string(item.resolved_answer)}"])
    return "\n".join(lines) + "\n"


def save_spec(spec: DrawingSpec, out_dir: Path) -> tuple[Path, Path]:
    """Atomically write the machine and human representations of one spec."""
    out_dir = Path(out_dir)
    toml_path = atomic_write_text(out_dir / "spec.toml", _toml(spec))
    md_path = atomic_write_text(
        out_dir / "spec.md", render_spec_markdown(spec))
    return toml_path, md_path


def _mapping(value, name: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a TOML table")
    return value


def _rows(value, name: str) -> tuple[dict, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{name} must be an array of tables")
    return tuple(_mapping(row, name) for row in value)


def _string(value, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    return value


def _list(value, name: str) -> list:
    if not isinstance(value, list):
        raise ValueError(f"{name} must be an array")
    return value


def load_spec(path: Path) -> DrawingSpec:
    """Load a spec file or directory and validate every persisted field."""
    from aturb.agent.spec import (
        DrawingSpec,
        SpecChain,
        SpecDimension,
        SpecNotes,
        SpecUnknown,
    )
    path = Path(path)
    if path.is_dir():
        path = path / "spec.toml"
    try:
        with path.open("rb") as handle:
            raw = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"invalid spec TOML: {exc}") from exc
    notes_raw = _mapping(raw.get("notes", {}), "notes")
    notes = SpecNotes(
        material=_string(notes_raw.get("material", "unknown"), "material"),
        thickness_mm=notes_raw.get("thickness_mm"),
        units=_string(notes_raw.get("units", "mm"), "units"),
        projection_angle=_string(notes_raw.get("projection_angle", "unknown"),
                                 "projection_angle"),
        scale=_string(notes_raw.get("scale", "unknown"), "scale"),
        hole_count=notes_raw.get("hole_count"),
        hole_diameters_mm=tuple(_list(
            notes_raw.get("hole_diameters_mm", []), "hole_diameters_mm")),
        general_notes=tuple(_string(item, "general note") for item in _list(
            notes_raw.get("general_notes", []), "general_notes")))
    dimensions = tuple(SpecDimension(
        id=_string(row.get("id", ""), "dimension id"),
        feature=_string(row.get("feature", ""), "dimension feature"),
        value=row.get("value", 0), unit=_string(row.get("unit", ""), "dimension unit"),
        tolerance=_string(row.get("tolerance", ""), "dimension tolerance"),
        view=_string(row.get("view", "unknown"), "dimension view"),
        confidence=_string(row.get("confidence", "medium"), "dimension confidence"))
        for row in _rows(raw.get("dimensions", []), "dimensions"))
    chains = tuple(SpecChain(
        total_id=_string(row.get("total_id", ""), "chain total_id"),
        part_ids=tuple(_string(item, "chain part id") for item in _list(
            row.get("part_ids", []), "chain part_ids")),
        note=_string(row.get("note", ""), "chain note"))
        for row in _rows(raw.get("chains", []), "chains"))
    unknowns = tuple(SpecUnknown(
        id=_string(row.get("id", ""), "unknown id"),
        field=_string(row.get("field", ""), "unknown field"),
        question=_string(row.get("question", ""), "unknown question"),
        resolved_answer=_string(row.get("resolved_answer", ""), "resolved_answer"))
        for row in _rows(raw.get("unknowns", []), "unknowns"))
    return DrawingSpec(
        status=_string(raw.get("status", ""), "status"),
        source_file=_string(raw.get("source_file", ""), "source_file"),
        summary=_string(raw.get("summary", ""), "summary"), notes=notes,
        dimensions=dimensions, chains=chains, unknowns=unknowns,
        prompt_version=_string(raw.get("prompt_version", ""), "prompt_version"))


def render_spec_requirement(spec: DrawingSpec) -> str:
    """Render confirmed intent as declarative natural-language requirements."""
    notes = spec.notes
    lines = ["Confirmed engineering requirement", f"Part: {spec.summary}",
             f"Material: {notes.material}", f"Drawing units: {notes.units}",
             f"Projection angle: {notes.projection_angle}", f"Scale: {notes.scale}"]
    if notes.thickness_mm is not None:
        lines.append(f"Thickness: {notes.thickness_mm:g} mm")
    if notes.hole_count is not None:
        lines.append(f"Hole count: {notes.hole_count}")
    if notes.hole_diameters_mm:
        values = ", ".join(f"{value:g}" for value in notes.hole_diameters_mm)
        lines.append(f"Hole diameters: {values} mm")
    lines.extend(f"General note: {note}" for note in notes.general_notes)
    lines.append("Confirmed dimensions:")
    for dim in spec.dimensions:
        tolerance = f" tolerance {dim.tolerance}" if dim.tolerance else ""
        lines.append(f"- {dim.id}: {dim.feature} = {dim.value:g} {dim.unit}"
                     f"{tolerance} ({dim.view} view)")
    lines.extend(f"- Clarification {item.field}: {item.resolved_answer}"
                 for item in spec.unknowns if item.resolved_answer)
    return "\n".join(lines) + "\n"


def _md(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_spec_markdown(spec: DrawingSpec) -> str:
    """Render a compact review document with explicit open questions."""
    badge = "CONFIRMED" if spec.status == "confirmed" else "PENDING CONFIRMATION"
    notes = spec.notes
    thickness = "unknown" if notes.thickness_mm is None else f"{notes.thickness_mm:g} mm"
    lines = ["# Drawing Specification", "", f"**{badge}**", "",
             f"Source: `{_md(spec.source_file) or 'unknown'}`", "",
             _md(spec.summary), "", "## Title-block notes", "", "| Field | Value |",
             "| --- | --- |", f"| Material | {_md(notes.material)} |",
             f"| Thickness | {_md(thickness)} |", f"| Units | {_md(notes.units)} |",
             f"| Projection angle | {_md(notes.projection_angle)} |",
             f"| Scale | {_md(notes.scale)} |", "", "## Dimensions", "",
             "| id | feature | value | unit | tolerance | view | confidence |",
             "| --- | --- | ---: | --- | --- | --- | --- |"]
    lines.extend(f"| {_md(dim.id)} | {_md(dim.feature)} | {dim.value:g} | "
                 f"{_md(dim.unit)} | {_md(dim.tolerance) or 'none'} | {_md(dim.view)} | "
                 f"{_md(dim.confidence)} |" for dim in spec.dimensions)
    if not spec.dimensions:
        lines.append("| none | | | | | | |")
    lines.extend(["", "## Dimension chains", ""])
    lines.extend(f"- `{_md(chain.total_id)}` = "
                 f"{' + '.join(f'`{_md(part)}`' for part in chain.part_ids)}"
                 f"{': ' + _md(chain.note) if chain.note else ''}"
                 for chain in spec.chains)
    if not spec.chains:
        lines.append("None.")
    lines.extend(["", "## Unknowns", ""])
    for item in spec.unknowns:
        state = "RESOLVED" if item.resolved_answer else "OPEN"
        answer = f" — {_md(item.resolved_answer)}" if item.resolved_answer else ""
        lines.append(f"- **{state}** `{_md(item.id)}` ({_md(item.field)}): "
                     f"{_md(item.question)}{answer}")
    if not spec.unknowns:
        lines.append("None.")
    return "\n".join(lines) + "\n"
