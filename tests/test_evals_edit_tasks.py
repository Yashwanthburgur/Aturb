"""Tests for the single-part edit tasks of the evaluation set.

The offline half checks the shape of the task folders: every task names itself,
holds a starting part, an instruction, a reference part and the generated
expected values, and it names no CAD system. The expected values are also
checked against the two part files, so a stale expectation file is caught.

The real half builds the tasks with the real backend pack and grades the
reference part against the expected values. It is marked freecad and never runs
in CI.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from aturb.agent.seed import seed_workspace
from aturb.config import active_pack, load_config, timeout_s
from aturb.evals.edit_expect import GENERATED_HEADER, param_expectations
from aturb.evals.edit_grade import grade_edit, load_expected_edit
from aturb.evals.edit_task import load_edit_task
from aturb.packs import default_packs_root, discover, load_runner

REPO_ROOT = Path(__file__).resolve().parents[1]
EDITS_DIR = REPO_ROOT / "evals" / "edits"
LOCAL_CONFIG = REPO_ROOT / "aturb.local.toml"

TASK_IDS = tuple(
    sorted(path.name for path in EDITS_DIR.glob("*") if path.is_dir()))
MIN_TASKS = 11  # starting default

CAD_TERMS = ("freecad", "partdesign", "sketcher", "solidworks", "onshape",
             "openscad", "fcstd")
LEAKS = ("expected_edit.toml", "oracle/")


def _task_dir(task_id: str) -> Path:
    """Return the folder of one edit task."""
    return EDITS_DIR / task_id


def _task(task_id: str):
    """Return the loaded edit task of one task folder."""
    return load_edit_task(_task_dir(task_id))


def _expected(task_id: str) -> dict:
    """Return the expected values of one edit task."""
    return load_expected_edit(_task_dir(task_id) / "expected_edit.toml")


def _oracle_file(task_id: str) -> Path:
    """Return the reference part file of one edit task."""
    task = _task(task_id)
    return _task_dir(task_id) / "oracle" / task.seed_part.name


def _backend():
    """Return the runner, the manifest and the timeout of the real pack."""
    if not LOCAL_CONFIG.is_file():
        pytest.skip("the local FreeCAD configuration is not on this machine")
    cfg = load_config(LOCAL_CONFIG)
    root = default_packs_root()
    manifests = discover(root)
    name = active_pack(cfg)
    return load_runner(name, cfg, root), manifests[name], timeout_s(cfg)


def _seed(part_file: Path, out_dir: Path, part_id: str):
    """Seed a workspace from one part file and return what it produced."""
    runner, pack, seconds = _backend()
    return seed_workspace(part_file, out_dir, part_id, runner, pack, seconds)


def test_the_edit_set_holds_at_least_five_tasks():
    """The edit set holds at least five single-part edit tasks."""
    assert len(TASK_IDS) >= MIN_TASKS


@pytest.mark.parametrize("task_id", TASK_IDS)
def test_the_task_file_loads_and_names_its_folder(task_id):
    """The task file of a task loads and names the folder it sits in."""
    task = _task(task_id)

    assert task.task_id == task_id
    assert task.part_id
    assert task.name
    assert task.description


@pytest.mark.parametrize("task_id", TASK_IDS)
def test_the_expected_values_load_and_match_the_task(task_id):
    """The expected values load, name the part and carry the generated header."""
    task = _task(task_id)
    expected = _expected(task_id)
    text = (_task_dir(task_id) / "expected_edit.toml").read_text(encoding="utf-8")

    assert expected["part_id"] == task.part_id
    assert text.startswith(GENERATED_HEADER)
    assert expected["volume_mm3"] > 0.0
    assert len(expected["bbox_size_mm"]) == 3
    assert expected["face_types"]


@pytest.mark.parametrize("task_id", TASK_IDS)
def test_the_task_holds_its_seed_oracle_and_instruction(task_id):
    """A task holds the starting part, the reference part and the instruction."""
    task = _task(task_id)
    instruction = task.instruction_file.read_text(encoding="utf-8")

    assert task.seed_part.is_file()
    assert _oracle_file(task_id).is_file()
    assert instruction.strip()
    for leak in LEAKS:
        assert leak not in instruction


@pytest.mark.parametrize("task_id", TASK_IDS)
def test_the_task_names_no_cad_system(task_id):
    """The task file and the instruction of a task name no CAD system."""
    folder = _task_dir(task_id)

    for path in (folder / "edit_task.toml", folder / "instruction.md"):
        text = path.read_text(encoding="utf-8").lower()
        for term in CAD_TERMS:
            assert term not in text, f"{path.name} names {term}"


@pytest.mark.parametrize("task_id", TASK_IDS)
def test_the_expected_values_match_the_seed_and_the_oracle(task_id):
    """The expected values are never stale: they match the two part files."""
    task = _task(task_id)
    expected = _expected(task_id)
    changed, unchanged = param_expectations(
        task.seed_part.read_text(encoding="utf-8"),
        _oracle_file(task_id).read_text(encoding="utf-8"))

    assert changed == expected["changed_params"]
    assert unchanged == expected["unchanged_params"]


@pytest.mark.freecad
@pytest.mark.parametrize("task_id", TASK_IDS)
def test_the_reference_part_passes_the_task(tmp_path, task_id):
    """The reference part of a task builds and grades as a perfect answer."""
    task = _task(task_id)
    workspace = tmp_path / "oracle_ws"

    result = _seed(_oracle_file(task_id), workspace, task.part_id)

    assert result.status == "ok", result.error
    grade = grade_edit(task, workspace)

    assert grade.passed is True
    assert grade.score == 1.0
    assert grade.drifted_params == ()


@pytest.mark.freecad
@pytest.mark.parametrize("task_id", TASK_IDS)
def test_the_unchanged_seed_cannot_pass_the_task(tmp_path, task_id):
    """The starting part of a task does not pass: a no-op edit is refused."""
    task = _task(task_id)
    workspace = tmp_path / "seed_ws"

    result = _seed(task.seed_part, workspace, task.part_id)

    assert result.status == "ok", result.error
    grade = grade_edit(task, workspace)

    assert grade.passed is False
    assert grade.score < 1.0
