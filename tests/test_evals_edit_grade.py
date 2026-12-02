"""Tests for the grader of one edited part.

The workspaces are built by hand and hold the packaged STEP fixture, so the
tests need no CAD at all.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from aturb.agent.revisions import ensure_history
from aturb.evals.edit_expect import format_expected_edit_toml
from aturb.evals.edit_grade import grade_edit, load_expected_edit
from aturb.evals.edit_task import EditTask, EditTaskError, load_edit_task

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_STEP = REPO_ROOT / "packs" / "stub" / "fixtures" / "plate_2holes.step"

TASK_ID = "plate_edit"
PART_ID = "plt0001"

TASK_FILE = (
    'task_id = "plate_edit"\npart_id = "plt0001"\n'
    'name = "Lengthen the plate"\n'
    'description = "Lengthen the plate from 120 mm to 130 mm."\n'
    'seed_part = "seed/plt0001_plate.stub"\n'
    'instruction_file = "instruction.md"\n')

MANIFEST = (
    'status = "ok"\npart_id = "plt0001"\n'
    'part_file = "project/parts/plt0001_candidate.stub"\n'
    'step_file = "project/out/plt0001/plt0001.step"\n'
    'is_valid = true\nis_single_solid = true\n')

MEASURED = {
    "volume_mm3": 35214.601837, "bbox_size_mm": [120.0, 60.0, 5.0],
    "hole_count": 2, "hole_diameters_mm": [10.0, 10.0],
    "face_types": {"cylinder": 2, "plane": 6},
}

SEED_SOURCE = "# --- PARAMS ---\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n# --- END PARAMS ---\n"
EDITED_SOURCE = "# --- PARAMS ---\nLENGTH_MM = 130.0\nWIDTH_MM = 60.0\n# --- END PARAMS ---\n"
DRIFTED_SOURCE = "# --- PARAMS ---\nLENGTH_MM = 130.0\nWIDTH_MM = 70.0\n# --- END PARAMS ---\n"
ONE_PARAM_SOURCE = "# --- PARAMS ---\nLENGTH_MM = 8.0\n# --- END PARAMS ---\n"


def _task(tmp_path: Path, seed_source: str = SEED_SOURCE) -> EditTask:
    """Write an edit task folder and return the task it holds."""
    folder = tmp_path / TASK_ID
    (folder / "seed").mkdir(parents=True, exist_ok=True)
    (folder / "seed" / "plt0001_plate.stub").write_text(
        seed_source, encoding="utf-8")
    (folder / "instruction.md").write_text(
        "Lengthen the plate to 130 mm.\n", encoding="utf-8")
    (folder / "edit_task.toml").write_text(TASK_FILE, encoding="utf-8")
    return load_edit_task(folder)


def _workspace(tmp_path: Path, source: str = EDITED_SOURCE) -> Path:
    """Build a workspace with one verified revision and return it."""
    workspace = tmp_path / "workspace"
    parts = workspace / "project" / "parts"
    out = workspace / "project" / "out" / PART_ID
    parts.mkdir(parents=True)
    out.mkdir(parents=True)
    (parts / "plt0001_candidate.stub").write_text(source, encoding="utf-8")
    (out / "plt0001.step").write_bytes(FIXTURE_STEP.read_bytes())
    (workspace / "result.toml").write_text(MANIFEST, encoding="utf-8")
    ensure_history(workspace)
    return workspace


def _expected(tmp_path, measured=None, changed=None, unchanged=None) -> Path:
    """Write an expectation file and return its path."""
    path = tmp_path / "expected_edit.toml"
    path.write_text(
        format_expected_edit_toml(
            PART_ID, measured or MEASURED, changed or {}, unchanged or []),
        encoding="utf-8")
    return path


def _grade(tmp_path, *, source=EDITED_SOURCE, measured=None, changed=None,
           unchanged=None, seed_source=SEED_SOURCE):
    """Build a task, a workspace and an expectation file, and grade them."""
    task = _task(tmp_path, seed_source)
    workspace = _workspace(tmp_path, source)
    expected = _expected(tmp_path, measured, changed, unchanged)
    return grade_edit(task, workspace, expected_path=expected)


def _check(grade, name: str):
    """Return the check of one name out of a grade."""
    return next(check for check in grade.checks if check.name == name)


def test_a_passing_workspace_scores_one(tmp_path):
    """A workspace that matches the expectations scores the full score."""
    grade = _grade(tmp_path, changed={"LENGTH_MM": "130.0"},
                   unchanged=["WIDTH_MM"])

    assert grade.passed is True
    assert grade.score == 1.0
    assert grade.max_score == 1.0
    assert grade.drifted_params == ()
    assert len(grade.checks) == 9
    assert all(check.passed for check in grade.checks)


@pytest.mark.parametrize("measured,name,wanted,got", [
    (dict(MEASURED, volume_mm3=100.0), "volume", "100.0", "35214.601837"),
    (dict(MEASURED, bbox_size_mm=[130.0, 60.0, 5.0]),
     "bbox_x", "130.0", "120.0"),
    (dict(MEASURED, hole_count=3), "hole_count", "3", "2"),
    (dict(MEASURED, hole_diameters_mm=[10.0, 12.0]), "hole_diameters",
     "12.0", "10.0"),
    (dict(MEASURED, face_types={"cylinder": 2, "plane": 5}), "face_types",
     "plane", "cylinder"),
])
def test_a_wrong_measurement_fails_its_check(
        tmp_path, measured, name, wanted, got):
    """A wrong measured value fails the check of that value."""
    grade = _grade(tmp_path, measured=measured)

    check = _check(grade, name)
    assert check.passed is False
    assert wanted in check.message
    assert got in check.message
    assert grade.passed is False
    assert grade.score < 1.0


def test_a_wrong_changed_parameter_fails_its_check(tmp_path):
    """A changed parameter that did not change fails its check."""
    grade = _grade(tmp_path, changed={"LENGTH_MM": "140.0"})

    check = _check(grade, "changed_params")
    assert check.passed is False
    assert "LENGTH_MM" in check.message
    assert "140.0" in check.message
    assert "130.0" in check.message


def test_a_numeric_equivalent_changed_parameter_passes(tmp_path):
    """A changed parameter of 8.0 matches an expected value of 8."""
    grade = _grade(tmp_path, source=ONE_PARAM_SOURCE,
                   changed={"LENGTH_MM": "8"})

    assert _check(grade, "changed_params").passed is True


def test_a_numeric_changed_parameter_passes(tmp_path):
    """A changed parameter of 8.0 matches an expected number of 8.0."""
    expected = tmp_path / "expected_edit.toml"
    expected.write_text(
        'part_id = "plt0001"\nvolume_mm3 = 35214.601837\n'
        'bbox_size_mm = [120.0, 60.0, 5.0]\nhole_count = 2\n'
        'hole_diameters_mm = [10.0, 10.0]\nunchanged_params = []\n\n'
        '[face_types]\ncylinder = 2\nplane = 6\n\n'
        '[changed_params]\nLENGTH_MM = 8.0\n', encoding="utf-8")
    task = _task(tmp_path)
    workspace = _workspace(tmp_path, ONE_PARAM_SOURCE)

    grade = grade_edit(task, workspace, expected_path=expected)

    assert _check(grade, "changed_params").passed is True


def test_the_empty_parameter_lists_pass_cleanly(tmp_path):
    """Empty changed and unchanged lists pass without a drift."""
    grade = _grade(tmp_path)

    assert _check(grade, "changed_params").passed is True
    assert _check(grade, "unchanged_params").passed is True
    assert grade.drifted_params == ()


def test_a_drifted_parameter_fails_its_check(tmp_path):
    """A parameter that had to stay the same and did not is a drift."""
    grade = _grade(tmp_path, source=DRIFTED_SOURCE, unchanged=["WIDTH_MM"])

    check = _check(grade, "unchanged_params")
    assert check.passed is False
    assert "WIDTH_MM" in check.message
    assert "60.0" in check.message
    assert "70.0" in check.message
    assert grade.drifted_params == ("WIDTH_MM",)


def test_a_removed_parameter_is_a_drift(tmp_path):
    """A parameter that was removed is a drift too."""
    grade = _grade(tmp_path, source=ONE_PARAM_SOURCE, unchanged=["WIDTH_MM"])

    assert _check(grade, "unchanged_params").passed is False
    assert grade.drifted_params == ("WIDTH_MM",)


@pytest.mark.parametrize("broken", ["missing", "corrupt"])
def test_a_broken_step_fails_cleanly(tmp_path, broken):
    """A workspace with a missing or corrupt STEP file fails every check."""
    task = _task(tmp_path)
    workspace = _workspace(tmp_path)
    step = (workspace / "revisions" / "r0001" / "project" / "out" / PART_ID
            / "plt0001.step")
    if broken == "missing":
        step.unlink()
    else:
        step.write_text("not a step file", encoding="utf-8")
    expected = _expected(tmp_path)

    grade = grade_edit(task, workspace, expected_path=expected)

    assert grade.passed is False
    assert grade.score == 0.0
    assert all(check.passed is False for check in grade.checks)


@pytest.mark.parametrize("text", [None, "part_id = = broken\n"])
def test_a_broken_expectation_file_raises(tmp_path, text):
    """An expectation file that is missing or broken cannot be graded."""
    task = _task(tmp_path)
    workspace = _workspace(tmp_path)
    expected = None
    if text is not None:
        expected = tmp_path / "expected_edit.toml"
        expected.write_text(text, encoding="utf-8")

    with pytest.raises(EditTaskError) as excinfo:
        grade_edit(task, workspace, expected_path=expected)

    assert "expected_edit.toml" in str(excinfo.value)


def test_a_wrong_field_type_raises(tmp_path):
    """An expectation file with a hole count that is not a number is refused."""
    expected = tmp_path / "expected_edit.toml"
    expected.write_text(
        'part_id = "plt0001"\nvolume_mm3 = 1.0\n'
        'bbox_size_mm = [1.0, 2.0, 3.0]\nhole_count = "two"\n'
        'hole_diameters_mm = []\nunchanged_params = []\n\n'
        '[face_types]\nplane = 6\n\n[changed_params]\n', encoding="utf-8")

    with pytest.raises(EditTaskError) as excinfo:
        load_expected_edit(expected)

    assert "hole_count" in str(excinfo.value)
