"""The report of what changed between a parent revision and a candidate revision.

A revision is compared with its parent, and the comparison is one frozen record
of the differences: the parameters that changed, the measured facts that
changed, the face counts that changed and the advisory findings that came or
went.

The report is pure data. It reads no file, opens no socket and names no CAD
system, so it can be written to a manifest and read back without a CAD.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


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
