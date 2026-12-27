"""Pure diff, formatting and coercion helpers for change reports."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from aturb.agent.params import ParamEntry, extract_params

if TYPE_CHECKING:
    from aturb.verify.engineering import EngineeringReport

PARAM_FLOAT_TOL = 1e-9  # starting default
FACT_TOL_MM = 1e-6  # starting default
_BARE_TOML_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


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


def _toml_key(key: str) -> str:
    """Return a valid TOML key (bare when safe, quoted otherwise)."""
    if _BARE_TOML_KEY_RE.match(key):
        return key
    return _toml_string(key)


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
    if isinstance(value, Mapping):
        pairs = [
            f"{_toml_key(str(k))} = {_toml_value(v)}"
            for k, v in value.items()
        ]
        return "{" + ", ".join(pairs) + "}"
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


def _text_section(heading: str, entries: tuple[Any, ...]) -> list[str]:
    """Return the lines of a section of plain names."""
    if not entries:
        return []
    lines = [heading]
    for entry in entries:
        lines.append(f"  {entry}")
    return lines
