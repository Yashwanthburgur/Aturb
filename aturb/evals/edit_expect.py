"""Measure the expected values of one single-part edit task.

The expectations of an edit task are measured from the exported STEP of its
oracle part and read from the parameter blocks of the seed and the oracle. The
module holds the measurement, the parameter comparison and the renderer of the
expectation file, so the same values are written every time.

The measuring library is imported inside ``measure_expected`` and not at the top
of the file, so importing this module never starts a CAD.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from aturb.agent.change_report import diff_params

GENERATED_HEADER = (
    "# GENERATED from oracle/ by tools/make_edit_expectations.py "
    "— do not edit by hand"
)

BARE_KEY_RE = re.compile(r"[A-Za-z0-9_-]+")


def measure_expected(step_path: Path) -> dict[str, Any]:
    """Measure the expected values of one exported STEP file.

    The result is a plain dict with the keys of the expectation file: the
    volume, the size of the bounding box, the number of holes, the diameters of
    the holes and the counts of the faces by surface type.
    """
    from aturb.verify.engineering import analyze_step
    from aturb.verify.faces import face_type_counts
    from aturb.verify.holes import find_holes
    from aturb.verify.step import load_step

    model = load_step(step_path)
    report = analyze_step(step_path)
    holes = find_holes(model)
    counts = face_type_counts(model)
    return {
        "volume_mm3": float(round(report.volume, 6)),
        "bbox_size_mm": [round(float(value), 6) for value in report.bbox_size],
        "hole_count": int(report.hole_count),
        "hole_diameters_mm": sorted(
            round(float(hole.diameter), 3) for hole in holes),
        "face_types": {name: int(counts[name]) for name in sorted(counts)},
    }


def param_expectations(
    seed_source: str,
    oracle_source: str,
) -> tuple[dict[str, str], list[str]]:
    """Return the changed and the unchanged parameters of one edit.

    Only a parameter that is in both sources and whose value changed is a
    changed parameter. A parameter that the oracle adds is left out, because a
    model that adds a feature may name it differently and still build the same
    geometry.
    """
    changes, _added, _removed, unchanged = diff_params(
        seed_source, oracle_source)
    changed = {name: after for name, _before, after in changes}
    return changed, sorted(unchanged)


def format_expected_edit_toml(
    part_id: str,
    measured: Mapping[str, Any],
    changed_params: Mapping[str, str],
    unchanged_params: Sequence[str],
    *,
    header: str = GENERATED_HEADER,
) -> str:
    """Render the expectation file of one edit task as TOML text.

    The text is deterministic: the same values always give the same file. It
    starts with the header, holds the top-level keys and ends with the two
    tables of the face counts and of the changed parameters.
    """
    face_types = measured["face_types"]
    lines = [
        header,
        f"part_id = {_toml_string(part_id)}",
        f"volume_mm3 = {_toml_float(measured['volume_mm3'])}",
        f"bbox_size_mm = {_toml_float_list(measured['bbox_size_mm'])}",
        f"hole_count = {int(measured['hole_count'])}",
        f"hole_diameters_mm = {_toml_float_list(measured['hole_diameters_mm'])}",
        f"unchanged_params = {_toml_string_list(unchanged_params)}",
        "",
        "[face_types]",
    ]
    for name in sorted(face_types):
        lines.append(f"{_toml_key(name)} = {int(face_types[name])}")
    lines.append("")
    lines.append("[changed_params]")
    for name in sorted(changed_params):
        lines.append(
            f"{_toml_key(name)} = {_toml_string(changed_params[name])}")
    return "\n".join(lines) + "\n"


def _toml_string(value: str) -> str:
    """Return a TOML basic string for a text."""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def _toml_key(name: str) -> str:
    """Return a TOML key for a name, quoted when it is not a bare key."""
    if BARE_KEY_RE.fullmatch(name):
        return name
    return _toml_string(name)


def _toml_float(value: Any) -> str:
    """Return a TOML float for a number."""
    return repr(float(value))


def _toml_float_list(values: Sequence[Any]) -> str:
    """Return a TOML array of floats."""
    return "[" + ", ".join(_toml_float(value) for value in values) + "]"


def _toml_string_list(values: Sequence[str]) -> str:
    """Return a TOML array of strings."""
    return "[" + ", ".join(_toml_string(value) for value in values) + "]"
