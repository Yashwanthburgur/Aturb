"""The report of what changed between a parent revision and a candidate revision.

A revision is compared with its parent, and the comparison is one frozen record
of the differences: the parameters that changed, the measured facts that
changed, the face counts that changed and the advisory findings that came or
went.

The parameter blocks of two sources are compared by ``diff_params``, which
reads the blocks as text and never runs the code of a part file. The measured
facts and the advisory findings are compared by ``diff_facts`` and ``diff_dfm``.
The face counts by surface type are compared by ``diff_face_types``. The report
of two revision folders is built by ``build_change_report``, rendered as plain
text by ``format_change_report`` and stored as TOML by ``write_change_report``.

The report is pure data and names no CAD system, so it is written and read without one.
"""

from __future__ import annotations

import json
import math
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aturb.agent.params import ParamEntry, extract_params
from aturb.agent.revisions import (
    MANIFEST_FILE_NAME,
    RevisionError,
    read_manifest,
    read_part_source,
)
from aturb.workspace.io import atomic_write_text
from aturb.workspace.paths import PathEscapeError, resolve_inside

if TYPE_CHECKING:
    from aturb.verify.engineering import EngineeringReport

PARAM_FLOAT_TOL = 1e-9  # starting default
FACT_TOL_MM = 1e-6  # starting default
CHANGE_REPORT_FILE = "change_report.toml"


@dataclass(frozen=True)
class ChangeReport:
    """Everything that differs between a parent revision and a candidate revision.

    ``param_changes`` holds the (name, before, after) triples of the parameters
    whose value changed, and ``fact_changes`` holds the (fact, before, after)
    triples of the measured facts that changed. ``face_type_changes`` holds the
    (type, before, after) triples of the face counts by surface type.

    ``params_unchanged`` names the parameters that stayed the same, ``dfm_new``
    and ``dfm_resolved`` name the advisory findings that came and went, and
    ``warnings`` holds advisory lines. None of those three makes a report
    non-empty on its own: a report is empty when nothing changed.
    """

    param_changes: tuple[tuple[str, str, str], ...] = ()
    params_added: tuple[str, ...] = ()
    params_removed: tuple[str, ...] = ()
    params_unchanged: tuple[str, ...] = ()
    fact_changes: tuple[tuple[str, str, str], ...] = ()
    face_type_changes: tuple[tuple[str, int, int], ...] = ()
    dfm_new: tuple[str, ...] = ()
    dfm_resolved: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def is_empty(self) -> bool:
        """True when nothing changed that the report is about.

        The unchanged parameters, the advisory findings and the warnings are
        context, not a change, so a report that holds only those is empty.
        """
        return not (self.param_changes or self.params_added
                    or self.params_removed or self.fact_changes
                    or self.face_type_changes)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON- and TOML-friendly dict of this report.

        Every tuple becomes a list, so the result holds nothing that a JSON
        writer or a TOML writer cannot write.
        """
        return {
            "param_changes": [list(change) for change in self.param_changes],
            "params_added": list(self.params_added),
            "params_removed": list(self.params_removed),
            "params_unchanged": list(self.params_unchanged),
            "fact_changes": [list(change) for change in self.fact_changes],
            "face_type_changes": [list(change) for change in self.face_type_changes],
            "dfm_new": list(self.dfm_new),
            "dfm_resolved": list(self.dfm_resolved),
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ChangeReport:
        """Build a report from a mapping, as written by ``to_dict``.

        A key the mapping does not hold defaults to an empty tuple, and every
        entry is coerced back to the frozen tuple of its field.
        """
        return cls(
            param_changes=_text_triples(
                data.get("param_changes", ()), "param_changes"),
            params_added=_texts(data.get("params_added", ()), "params_added"),
            params_removed=_texts(
                data.get("params_removed", ()), "params_removed"),
            params_unchanged=_texts(
                data.get("params_unchanged", ()), "params_unchanged"),
            fact_changes=_text_triples(
                data.get("fact_changes", ()), "fact_changes"),
            face_type_changes=_count_triples(
                data.get("face_type_changes", ())),
            dfm_new=_texts(data.get("dfm_new", ()), "dfm_new"),
            dfm_resolved=_texts(data.get("dfm_resolved", ()), "dfm_resolved"),
            warnings=_texts(data.get("warnings", ()), "warnings"),
        )


def diff_params(
    before_source: str,
    after_source: str,
) -> tuple[
    tuple[tuple[str, str, str], ...],
    tuple[str, ...],
    tuple[str, ...],
    tuple[str, ...],
]:
    """Return the parameter differences between two part sources.

    The result is the (changes, added, removed, unchanged) tuple. A change is
    a (name, before, after) triple of the stripped values, and the three name
    tuples hold the names of the parameters that came, went or stayed. Every
    tuple is sorted by parameter name.

    Two values that are the same number are the same value, so ``10.0`` and
    ``10`` are not a change, and neither is a difference below
    ``PARAM_FLOAT_TOL``. A value that is not a number is compared as text.
    """
    before = _by_name(extract_params(before_source))
    after = _by_name(extract_params(after_source))
    changes: list[tuple[str, str, str]] = []
    unchanged: list[str] = []
    for name in sorted(before.keys() & after.keys()):
        old = before[name].strip()
        new = after[name].strip()
        if _values_differ(old, new):
            changes.append((name, old, new))
        else:
            unchanged.append(name)
    added = tuple(sorted(after.keys() - before.keys()))
    removed = tuple(sorted(before.keys() - after.keys()))
    return (tuple(changes), added, removed, tuple(unchanged))


def diff_facts(
    before: EngineeringReport,
    after: EngineeringReport,
    tol_mm: float = FACT_TOL_MM,
) -> tuple[tuple[str, str, str], ...]:
    """Return the measured facts that differ between two engineering reports.

    The result holds one (fact, before, after) triple for every fact that
    changed, in the fixed order of the facts. A number is written with three
    decimals and a fact that could not be measured is written as ``none``.
    Two numbers are the same number when they differ by no more than ``tol_mm``,
    and a fact that was measured and is no longer measured always changed.
    """
    changes = []
    for (name, old), (_, new) in zip(
            _fact_values(before), _fact_values(after), strict=True):
        if _fact_changed(name, old, new, tol_mm):
            changes.append(
                (name, _format_fact(name, old), _format_fact(name, new)))
    return tuple(changes)


def diff_dfm(
    before: EngineeringReport,
    after: EngineeringReport,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return the advisory DFM codes that came and the ones that went.

    The result is the (new_codes, resolved_codes) tuple. A code in both
    reports is in neither, and a code held twice is counted once.
    """
    before_codes = {finding.code for finding in before.dfm_findings}
    after_codes = {finding.code for finding in after.dfm_findings}
    return (tuple(sorted(after_codes - before_codes)),
            tuple(sorted(before_codes - after_codes)))


def diff_face_types(
    before: Mapping[str, int],
    after: Mapping[str, int],
) -> tuple[tuple[str, int, int], ...]:
    """Return the face counts by surface type that differ between two shapes.

    The result holds one (surface_type, before, after) triple for every surface
    type whose count changed. A surface type that one shape does not hold has a
    count of zero, so a type that came or went is reported too. Every triple is
    sorted by surface type.
    """
    changes = []
    for surface_type in sorted(before.keys() | after.keys()):
        old = before.get(surface_type, 0)
        new = after.get(surface_type, 0)
        if old != new:
            changes.append((surface_type, old, new))
    return tuple(changes)


def build_change_report(parent_dir: Path, candidate_dir: Path) -> ChangeReport:
    """Return the report of what changed between two revision folders.

    Each folder is inspected on its own: its manifest, its part source and its
    exported STEP. A folder that cannot be read is refused with a ValueError
    that names the folder, so the caller knows which side is broken. The CAD
    libraries are imported inside the helper, so importing this module never
    starts a CAD.
    """
    parent = _inspect_revision("parent", parent_dir)
    candidate = _inspect_revision("candidate", candidate_dir)
    changes, added, removed, unchanged = diff_params(
        parent.source, candidate.source)
    dfm_new, dfm_resolved = diff_dfm(parent.report, candidate.report)
    return ChangeReport(
        param_changes=changes, params_added=added, params_removed=removed,
        params_unchanged=unchanged,
        fact_changes=diff_facts(parent.report, candidate.report),
        face_type_changes=diff_face_types(parent.faces, candidate.faces),
        dfm_new=dfm_new, dfm_resolved=dfm_resolved, warnings=(),
    )


def format_change_report(report: ChangeReport) -> str:
    """Return a plain-text summary of a change report.

    The summary is compact and deterministic: the same report always gives the
    same text. A section with nothing in it is left out, so the reader sees
    only what changed. A report with no change says so on its first line and
    still lists the warnings and the number of unchanged parameters.
    """
    lines: list[str] = []
    if report.is_empty():
        lines.append("No geometric or parameter change was detected.")
    lines.extend(_triple_section("Changed parameters:", report.param_changes))
    lines.extend(_text_section("Added parameters:", report.params_added))
    lines.extend(_text_section("Removed parameters:", report.params_removed))
    lines.extend(_triple_section("Measured changes:", report.fact_changes))
    lines.extend(_triple_section("Faces by type:", report.face_type_changes))
    lines.extend(_text_section("New DFM findings:", report.dfm_new))
    lines.extend(_text_section("Resolved DFM findings:", report.dfm_resolved))
    lines.extend(_text_section("Warnings:", report.warnings))
    lines.append(f"Unchanged parameters: {len(report.params_unchanged)}")
    return "\n".join(lines)


def write_change_report(revision_dir: Path, report: ChangeReport) -> Path:
    """Write a change report to a revision folder as TOML and return its path.

    One line per field, in the order of ``to_dict``, written atomically.
    """
    target = Path(revision_dir) / CHANGE_REPORT_FILE
    lines = [f"{key} = {_toml_value(value)}" for key,
             value in report.to_dict().items()]
    atomic_write_text(target, "\n".join(lines) + "\n")
    return target


def read_change_report(revision_dir: Path) -> ChangeReport | None:
    """Read the change report of a revision folder, or None when it has none.

    A broken report raises a ``RevisionError`` that names the file.
    """
    target = Path(revision_dir) / CHANGE_REPORT_FILE
    if not target.exists():
        return None
    try:
        with target.open("rb") as handle:
            return ChangeReport.from_dict(tomllib.load(handle))
    except (OSError, tomllib.TOMLDecodeError, ValueError) as exc:
        raise RevisionError(
            f"the change report at {target} is unreadable: {exc}") from exc


def _toml_value(value: Any) -> str:
    """Return the TOML text of one value of a change report."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return _toml_string(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    raise ValueError(f"a change report holds an unsupported value: {value!r}")


def _toml_string(value: str) -> str:
    """Return a TOML basic string for a text."""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def _text_triples(entries: Any, key: str) -> tuple[tuple[str, str, str], ...]:
    """Return the (name, before, after) triples of one field."""
    triples = []
    for entry in _entries(entries, key):
        first, second, third = _three_values(entry, key)
        triples.append((str(first), str(second), str(third)))
    return tuple(triples)


def _count_triples(entries: Any) -> tuple[tuple[str, int, int], ...]:
    """Return the (type, before, after) triples of the face type changes."""
    triples = []
    for entry in _entries(entries, "face_type_changes"):
        first, before, after = _three_values(entry, "face_type_changes")
        triples.append((str(first), int(before), int(after)))
    return tuple(triples)


def _texts(entries: Any, key: str) -> tuple[str, ...]:
    """Return the text entries of one field."""
    return tuple(str(entry) for entry in _entries(entries, key))


def _entries(entries: Any, key: str) -> tuple[Any, ...]:
    """Return the entries of one field, or raise when it holds none."""
    if isinstance(entries, (str, bytes)):
        raise ValueError(f"{key} must hold a list of entries, got a text")
    try:
        return tuple(entries)
    except TypeError as exc:
        raise ValueError(
            f"{key} must hold a list of entries, got {entries!r}") from exc


def _three_values(entry: Any, key: str) -> tuple[Any, Any, Any]:
    """Return the three values of one entry, or raise when it holds fewer."""
    if isinstance(entry, (str, bytes)):
        raise ValueError(
            f"every entry of {key} must hold three values, got a text")
    try:
        values = tuple(entry)
    except TypeError as exc:
        raise ValueError(
            f"every entry of {key} must hold three values, got {entry!r}") from exc
    if len(values) != 3:
        raise ValueError(
            f"every entry of {key} must hold three values, got {len(values)}")
    return values


def _by_name(entries: tuple[ParamEntry, ...]) -> dict[str, str]:
    """Return the value of every parameter, keyed by its name.

    A name the block holds twice keeps its last value, because the block is
    read from the top down and the last assignment is the one in force.
    """
    return {entry.name: entry.value for entry in entries}


def _values_differ(before: str, after: str) -> bool:
    """True when two parameter values are not the same value.

    Two numbers are the same value when they differ by no more than
    ``PARAM_FLOAT_TOL``. A value that is not a number is the same value when
    its text is the same.
    """
    if before == after:
        return False
    old = _finite_float(before)
    new = _finite_float(after)
    if old is None or new is None:
        return True
    return abs(old - new) > PARAM_FLOAT_TOL


def _finite_float(text: str) -> float | None:
    """Return a value as a finite number, or None when it is not one."""
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _fact_values(report: EngineeringReport) -> tuple[tuple[str, Any], ...]:
    """Return the eight measured facts of a report, in their fixed order."""
    size = report.bbox_size
    return (
        ("volume", report.volume),
        ("surface_area", report.surface_area),
        ("bbox_x", size[0]), ("bbox_y", size[1]), ("bbox_z", size[2]),
        ("hole_count", report.hole_count),
        ("min_hole_spacing_mm", report.min_hole_spacing_mm),
        ("min_edge_margin_mm", report.min_edge_margin_mm),
    )


def _fact_changed(name: str, before: Any, after: Any, tol_mm: float) -> bool:
    """True when one measured fact is not the same in the two reports."""
    if name == "hole_count":
        return before != after
    if before is None or after is None:
        return before is not after
    if not (math.isfinite(before) and math.isfinite(after)):
        return before != after
    return abs(before - after) > tol_mm


def _format_fact(name: str, value: Any) -> str:
    """Return one measured fact as the text of a change report."""
    if name == "hole_count":
        return str(value)
    if value is None:
        return "none"
    return f"{value:.3f}"


@dataclass(frozen=True)
class _Revision:
    """What one revision folder holds: its source, its report and its faces."""

    source: str
    report: EngineeringReport
    faces: dict[str, int]


def _inspect_revision(label: str, revision_dir: Path) -> _Revision:
    """Return what one revision folder holds, or refuse it with a ValueError."""
    from aturb.verify.engineering import analyze_step
    from aturb.verify.faces import face_type_counts
    from aturb.verify.step import StepLoadError, load_step

    revision_dir = Path(revision_dir)
    try:
        manifest = read_manifest(revision_dir / MANIFEST_FILE_NAME)
    except RevisionError as exc:
        raise ValueError(f"the {label} manifest is unreadable: {exc}") from exc
    try:
        source = read_part_source(revision_dir, manifest)
    except RevisionError as exc:
        raise ValueError(f"the {label} source is unreadable: {exc}") from exc
    step_rel = manifest.get("step_file")
    if not isinstance(step_rel, str) or not step_rel.strip():
        raise ValueError(f"the {label} revision names no STEP file")
    try:
        step_path = resolve_inside(revision_dir, step_rel)
    except (PathEscapeError, OSError, ValueError) as exc:
        raise ValueError(
            f"the STEP file of the {label} revision is not inside it") from exc
    if not step_path.is_file():
        raise ValueError(f"the {label} revision has no STEP file")
    try:
        report = analyze_step(step_path)
        faces = face_type_counts(load_step(step_path))
    except (StepLoadError, OSError) as exc:
        raise ValueError(
            f"the STEP file of the {label} revision cannot be read: {exc}") from exc
    return _Revision(source=source, report=report, faces=faces)


def _triple_section(heading: str, entries: tuple[Any, ...]) -> list[str]:
    """Return the lines of a section of (name, before, after) triples."""
    if not entries:
        return []
    lines = [heading]
    for name, before, after in entries:
        lines.append(f"  {name}  {before} -> {after}")
    return lines


def _text_section(heading: str, entries: tuple[Any, ...]) -> list[str]:
    """Return the lines of a section of plain names."""
    if not entries:
        return []
    lines = [heading]
    for entry in entries:
        lines.append(f"  {entry}")
    return lines
