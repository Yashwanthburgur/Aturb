"""Tests for the expected values of a single-part edit task.

The measurement reads the exported STEP of the oracle part, the parameter
comparison reads the two parameter blocks as text, and the renderer writes the
expectation file. The module stays lazy: importing it never loads the
measuring library.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

from aturb.evals.edit_expect import (
    GENERATED_HEADER,
    format_expected_edit_toml,
    measure_expected,
    param_expectations,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_STEP = REPO_ROOT / "packs" / "stub" / "fixtures" / "plate_2holes.step"

SEED_SOURCE = """\
# --- PARAMS ---
LENGTH_MM = 120.0
WIDTH_MM = 60.0
THICKNESS_MM = 10.0
# --- END PARAMS ---
"""

ORACLE_SOURCE = """\
# --- PARAMS ---
LENGTH_MM = 130.0
WIDTH_MM = 60.0
THICKNESS_MM = 10
FILLET_MM = 2.0
# --- END PARAMS ---
"""

MEASURED = {
    "volume_mm3": 35214.601837,
    "bbox_size_mm": [120.0, 60.0, 5.0],
    "hole_count": 2,
    "hole_diameters_mm": [10.0, 10.0],
    "face_types": {"cylinder": 2, "plane": 6},
}

LAZY_CHECK = (
    "import sys, aturb.evals.edit_expect; "
    "bad=[m for m in ('build123d','OCP','numpy','scipy','sklearn',"
    "'aturb.verify') if m in sys.modules]; "
    "print('lazy check forbidden:', bad); assert not bad"
)


def test_the_measurement_holds_the_expected_keys():
    """The measurement holds exactly the keys of the expectation file."""
    measured = measure_expected(FIXTURE_STEP)

    assert set(measured) == {
        "volume_mm3", "bbox_size_mm", "hole_count", "hole_diameters_mm",
        "face_types"}


def test_the_measurement_reads_the_fixture():
    """The measurement of the fixture holds the values of the fixture."""
    measured = measure_expected(FIXTURE_STEP)

    assert measured["hole_count"] == 2
    assert measured["hole_diameters_mm"] == [10.0, 10.0]
    assert measured["face_types"] == {"cylinder": 2, "plane": 6}
    assert measured["volume_mm3"] > 0
    assert len(measured["bbox_size_mm"]) == 3


def test_the_measurement_holds_plain_types():
    """The measurement holds plain numbers, not objects of the core."""
    measured = measure_expected(FIXTURE_STEP)

    assert isinstance(measured["volume_mm3"], float)
    assert isinstance(measured["bbox_size_mm"], list)
    assert isinstance(measured["hole_count"], int)
    assert isinstance(measured["hole_diameters_mm"], list)
    assert isinstance(measured["face_types"], dict)


def test_the_changed_parameter_is_the_one_that_changed():
    """A parameter whose value changed is a changed parameter."""
    changed, unchanged = param_expectations(SEED_SOURCE, ORACLE_SOURCE)

    assert changed == {"LENGTH_MM": "130.0"}
    assert unchanged == ["THICKNESS_MM", "WIDTH_MM"]


def test_a_parameter_the_oracle_adds_is_not_a_change():
    """A parameter that only the oracle holds is in neither list."""
    changed, unchanged = param_expectations(SEED_SOURCE, ORACLE_SOURCE)

    assert "FILLET_MM" not in changed
    assert "FILLET_MM" not in unchanged


def test_the_rendered_file_starts_with_the_header():
    """The rendered file starts with the header and ends with one newline."""
    text = format_expected_edit_toml("plt0001", MEASURED, {}, [])

    assert text.splitlines()[0] == GENERATED_HEADER
    assert text.endswith("\n")
    assert not text.endswith("\n\n")


def test_the_rendered_file_round_trips():
    """The rendered file parses back into the values it was made from."""
    changed = {"LENGTH_MM": "130.0"}
    unchanged = ["WIDTH_MM"]

    text = format_expected_edit_toml("plt0001", MEASURED, changed, unchanged)
    parsed = tomllib.loads(text)

    assert parsed == {
        "part_id": "plt0001",
        "volume_mm3": 35214.601837,
        "bbox_size_mm": [120.0, 60.0, 5.0],
        "hole_count": 2,
        "hole_diameters_mm": [10.0, 10.0],
        "unchanged_params": ["WIDTH_MM"],
        "face_types": {"cylinder": 2, "plane": 6},
        "changed_params": {"LENGTH_MM": "130.0"},
    }


def test_the_empty_tables_round_trip():
    """An empty table and an empty list parse back as empty."""
    text = format_expected_edit_toml("plt0001", MEASURED, {}, [])
    parsed = tomllib.loads(text)

    assert parsed["changed_params"] == {}
    assert parsed["unchanged_params"] == []


def test_a_special_value_round_trips():
    """A value with quotes, a backslash and a newline parses back unchanged."""
    changed = {"NOTE_MM": 'a "quoted" \\ value\nwith a tab\t'}

    text = format_expected_edit_toml("plt0001", MEASURED, changed, [])
    parsed = tomllib.loads(text)

    assert parsed["changed_params"] == changed


def test_importing_the_module_loads_no_measuring_library():
    """Importing the module loads no measuring library."""
    result = subprocess.run(
        [sys.executable, "-c", LAZY_CHECK], capture_output=True, text=True,
        cwd=REPO_ROOT)

    assert result.returncode == 0, result.stderr
    assert "lazy check forbidden: []" in result.stdout
