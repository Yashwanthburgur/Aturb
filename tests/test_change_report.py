"""Tests for the change report.

The report is pure data: it says what differs between a parent revision and a
candidate revision, and it survives a round trip through a plain dict and
through JSON without losing a single value.
"""

from __future__ import annotations

import ast
import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from aturb.agent.change_report import ChangeReport

REPO_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = REPO_ROOT / "aturb" / "agent" / "change_report.py"

KEYS = (
    "param_changes",
    "params_added",
    "params_removed",
    "params_unchanged",
    "fact_changes",
    "face_type_changes",
    "dfm_new",
    "dfm_resolved",
    "warnings",
)

FULL_REPORT = ChangeReport(
    param_changes=(("LENGTH_MM", "120.0", "140.0"),),
    params_added=("WIDTH_MM",),
    params_removed=("THICKNESS_MM",),
    params_unchanged=("HOLE_DIA_MM",),
    fact_changes=(("volume", "35214.6", "41000.0"),),
    face_type_changes=(("cylinder", 2, 4),),
    dfm_new=("DFM2",),
    dfm_resolved=("DFM1",),
    warnings=("the part is close to the limit",),
)


def test_a_default_report_is_empty():
    """A report that was never filled holds nothing and is empty."""
    report = ChangeReport()

    assert report.is_empty() is True
    assert report.to_dict() == {key: [] for key in KEYS}


@pytest.mark.parametrize("field,value", [
    ("params_unchanged", ("HOLE_DIA_MM",)),
    ("dfm_new", ("DFM2",)),
    ("dfm_resolved", ("DFM1",)),
    ("warnings", ("a warning",)),
])
def test_a_report_with_only_context_is_empty(field, value):
    """Context alone is not a change, so the report stays empty."""
    report = ChangeReport(**{field: value})

    assert report.is_empty() is True


@pytest.mark.parametrize("field,value", [
    ("param_changes", (("LENGTH_MM", "120.0", "140.0"),)),
    ("params_added", ("WIDTH_MM",)),
    ("params_removed", ("THICKNESS_MM",)),
    ("fact_changes", (("volume", "35214.6", "41000.0"),)),
    ("face_type_changes", (("cylinder", 2, 4),)),
])
def test_a_report_with_one_change_is_not_empty(field, value):
    """One change of any kind makes the report non-empty."""
    report = ChangeReport(**{field: value})

    assert report.is_empty() is False


def test_the_dict_holds_every_key_as_a_list():
    """The dict of a report holds every key, and every value is a list."""
    data = FULL_REPORT.to_dict()

    assert set(data) == set(KEYS)
    assert all(isinstance(value, list) for value in data.values())
    assert data["param_changes"] == [["LENGTH_MM", "120.0", "140.0"]]
    assert data["face_type_changes"] == [["cylinder", 2, 4]]
    assert data["params_added"] == ["WIDTH_MM"]


def test_an_empty_report_survives_a_round_trip():
    """An empty report comes back exactly as it went in."""
    restored = ChangeReport.from_dict(ChangeReport().to_dict())

    assert restored == ChangeReport()
    assert restored.is_empty() is True
    assert restored.param_changes == ()
    assert isinstance(restored.param_changes, tuple)


def test_a_full_report_survives_a_round_trip():
    """A full report comes back exactly as it went in."""
    restored = ChangeReport.from_dict(FULL_REPORT.to_dict())

    assert restored == FULL_REPORT
    assert restored.param_changes == (("LENGTH_MM", "120.0", "140.0"),)
    assert restored.face_type_changes == (("cylinder", 2, 4),)
    assert restored.params_added == ("WIDTH_MM",)
    assert isinstance(restored.param_changes[0], tuple)
    assert isinstance(restored.face_type_changes[0], tuple)
    assert isinstance(restored.face_type_changes[0][1], int)
    assert isinstance(restored.params_added, tuple)


def test_a_full_report_survives_a_json_round_trip():
    """A full report comes back the same after a JSON round trip."""
    text = json.dumps(FULL_REPORT.to_dict())

    restored = ChangeReport.from_dict(json.loads(text))

    assert restored == FULL_REPORT


def test_a_report_from_an_empty_mapping_has_the_defaults():
    """A mapping without any key gives a report with the default fields."""
    report = ChangeReport.from_dict({})

    assert report == ChangeReport()
    assert report.is_empty() is True


@pytest.mark.parametrize("key", [
    "param_changes",
    "fact_changes",
    "face_type_changes",
])
def test_a_malformed_entry_raises(key):
    """An entry that does not hold three values is refused."""
    with pytest.raises(ValueError):
        ChangeReport.from_dict({key: [["only", "two"]]})


def test_an_entry_with_four_values_raises():
    """An entry that holds too many values is refused."""
    with pytest.raises(ValueError):
        ChangeReport.from_dict({"param_changes": [["a", "b", "c", "d"]]})


def test_a_report_is_immutable():
    """A report cannot be changed after it is made."""
    with pytest.raises(FrozenInstanceError):
        FULL_REPORT.warnings = ("something else",)


def test_the_module_imports_no_cad_library():
    """The report module stays pure, so the CLI starts without a CAD."""
    tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")

    assert not any(name.split(".")[0] in {
                   "build123d", "OCP"} for name in imported)
    assert not any(name.startswith("aturb.verify") for name in imported)
