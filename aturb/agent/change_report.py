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

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aturb.agent.change_report_helpers import FACT_TOL_MM as FACT_TOL_MM
from aturb.agent.change_report_helpers import PARAM_FLOAT_TOL as PARAM_FLOAT_TOL
from aturb.agent.change_report_helpers import _by_name as _by_name
from aturb.agent.change_report_helpers import _count_triples as _count_triples
from aturb.agent.change_report_helpers import _entries as _entries
from aturb.agent.change_report_helpers import _fact_changed as _fact_changed
from aturb.agent.change_report_helpers import _fact_values as _fact_values
from aturb.agent.change_report_helpers import _finite_float as _finite_float
from aturb.agent.change_report_helpers import _format_fact as _format_fact
from aturb.agent.change_report_helpers import _text_section as _text_section
from aturb.agent.change_report_helpers import _text_triples as _text_triples
from aturb.agent.change_report_helpers import _texts as _texts
from aturb.agent.change_report_helpers import _three_values as _three_values
from aturb.agent.change_report_helpers import _toml_string as _toml_string
from aturb.agent.change_report_helpers import _toml_value as _toml_value
from aturb.agent.change_report_helpers import _values_differ as _values_differ
from aturb.agent.change_report_helpers import diff_face_types as diff_face_types
from aturb.agent.change_report_helpers import diff_facts as diff_facts
from aturb.agent.change_report_helpers import diff_params as diff_params
from aturb.agent.drift import DriftAdvisory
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
    drift_advisories: tuple[DriftAdvisory, ...] = ()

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
            "drift_advisories": [item.to_dict() for item in self.drift_advisories],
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
            drift_advisories=_drift_advisories(
                data.get("drift_advisories", ())),
        )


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
    coupled = tuple(
        item.message for item in report.drift_advisories
        if item.kind == "coupled_declared"
    )
    lines.extend(_text_section("Coupled parameters:", coupled))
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


def _drift_advisories(entries: Any) -> tuple[DriftAdvisory, ...]:
    """Return the structured drift advisories of a serialized change report."""
    return tuple(
        DriftAdvisory.from_dict(entry)
        for entry in _entries(entries, "drift_advisories")
    )


def _triple_section(heading: str, entries: tuple[Any, ...]) -> list[str]:
    """Return the lines of a section of (name, before, after) triples."""
    if not entries:
        return []
    lines = [heading]
    for name, before, after in entries:
        lines.append(f"  {name}  {before} -> {after}")
    return lines
