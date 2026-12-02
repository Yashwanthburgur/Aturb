"""Tests for the generator of the expected values of an edit task.

The generator builds the oracle part of a task through the stub pack, measures
the exported STEP and writes the expectation file. A broken oracle never leaves
a broken expectation file behind.
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

import pytest

from aturb.evals.edit_expect import GENERATED_HEADER

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from make_edit_expectations import main, make_edit_expectations  # noqa: E402

TASK_ID = "plate_edit"
PART_ID = "plt0001"
PART_NAME = "plt0001_plate.stub"

SEED_SOURCE = """\
# --- PARAMS ---
LENGTH_MM = 120.0
WIDTH_MM = 60.0
# --- END PARAMS ---
"""

ORACLE_SOURCE = """\
# --- PARAMS ---
LENGTH_MM = 130.0
WIDTH_MM = 60.0
# --- END PARAMS ---
"""

FAILING_SOURCE = "# STUB: fail=syntax_error\n"

TASK_FILE = """\
task_id = "plate_edit"
part_id = "plt0001"
name = "Lengthen the plate"
description = "Lengthen the plate from 120 mm to 130 mm."
seed_part = "seed/plt0001_plate.stub"
instruction_file = "instruction.md"
"""

CONFIG_FILE = """\
active_pack = "stub"

[timeouts]
build_s = 60
"""


def _task_folder(tmp_path: Path, oracle_source: str = ORACLE_SOURCE) -> Path:
    """Write a complete edit task folder and return it."""
    folder = tmp_path / TASK_ID
    (folder / "seed").mkdir(parents=True, exist_ok=True)
    (folder / "oracle").mkdir(parents=True, exist_ok=True)
    (folder / "seed" / PART_NAME).write_text(SEED_SOURCE, encoding="utf-8")
    (folder / "oracle" / PART_NAME).write_text(oracle_source, encoding="utf-8")
    (folder / "instruction.md").write_text(
        "Lengthen the plate to 130 mm.\n", encoding="utf-8")
    (folder / "edit_task.toml").write_text(TASK_FILE, encoding="utf-8")
    return folder


def _config(tmp_path: Path) -> Path:
    """Write a configuration that uses the stub pack and return it."""
    path = tmp_path / "aturb.toml"
    path.write_text(CONFIG_FILE, encoding="utf-8")
    return path


def test_the_expectation_file_is_written(tmp_path):
    """The generator writes the expectation file of the task."""
    folder = _task_folder(tmp_path)

    written = make_edit_expectations(folder, config_path=_config(tmp_path))

    assert written == (folder / "expected_edit.toml").resolve()
    assert written.is_file()


def test_the_expectation_file_holds_the_measured_values(tmp_path):
    """The expectation file holds the values of the oracle part."""
    folder = _task_folder(tmp_path)

    written = make_edit_expectations(folder, config_path=_config(tmp_path))

    with written.open("rb") as handle:
        parsed = tomllib.load(handle)
    assert parsed["part_id"] == PART_ID
    assert parsed["volume_mm3"] == 35214.601837
    assert parsed["bbox_size_mm"] == [120.0, 60.0, 5.0]
    assert parsed["hole_count"] == 2
    assert parsed["hole_diameters_mm"] == [10.0, 10.0]
    assert parsed["face_types"] == {"cylinder": 2, "plane": 6}
    assert parsed["changed_params"] == {"LENGTH_MM": "130.0"}
    assert parsed["unchanged_params"] == ["WIDTH_MM"]


def test_the_expectation_file_starts_with_the_header(tmp_path):
    """The expectation file starts with the generated header."""
    folder = _task_folder(tmp_path)

    written = make_edit_expectations(folder, config_path=_config(tmp_path))

    assert written.read_text(
        encoding="utf-8").splitlines()[0] == GENERATED_HEADER


def test_the_command_line_writes_the_expectation_file(tmp_path, capsys):
    """The command line writes the file and prints where it went."""
    folder = _task_folder(tmp_path)

    code = main([str(folder), "--config", str(_config(tmp_path))])

    assert code == 0
    assert (folder / "expected_edit.toml").is_file()
    assert "expected_edit.toml" in capsys.readouterr().out


def test_a_missing_oracle_file_is_refused(tmp_path):
    """A task without an oracle part is refused."""
    folder = _task_folder(tmp_path)
    (folder / "oracle" / PART_NAME).unlink()

    with pytest.raises(ValueError) as excinfo:
        make_edit_expectations(folder, config_path=_config(tmp_path))

    assert "oracle/" in str(excinfo.value)


def test_a_missing_oracle_file_exits_two(tmp_path, capsys):
    """A task without an oracle part is an input error of the command line."""
    folder = _task_folder(tmp_path)
    (folder / "oracle" / PART_NAME).unlink()

    code = main([str(folder), "--config", str(_config(tmp_path))])

    assert code == 2
    assert "oracle/" in capsys.readouterr().err


def test_a_failing_oracle_build_exits_one(tmp_path, capsys):
    """An oracle that does not build is a build failure of the command line."""
    folder = _task_folder(tmp_path, FAILING_SOURCE)

    code = main([str(folder), "--config", str(_config(tmp_path))])

    assert code == 1
    assert "error:" in capsys.readouterr().err


def test_a_failing_oracle_build_writes_no_file(tmp_path):
    """An oracle that does not build leaves no expectation file behind."""
    folder = _task_folder(tmp_path, FAILING_SOURCE)

    with pytest.raises(RuntimeError):
        make_edit_expectations(folder, config_path=_config(tmp_path))

    assert not (folder / "expected_edit.toml").exists()
