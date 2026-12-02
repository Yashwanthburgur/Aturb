"""Tests for the edit task file loader.

The loader is the gate in front of a single-part edit task. It refuses a task
file that cannot be trusted, it keeps every path inside the task folder, and
it stays lazy: reading a task never pulls in a heavy dependency.
"""

from __future__ import annotations

import dataclasses
import subprocess
import sys
from pathlib import Path

import pytest

from aturb.evals.edit_task import EditTask, EditTaskError, load_edit_task

TASK_ID = "plate_edit"
REQUIRED_KEYS = ("task_id", "part_id", "name", "description",
                 "seed_part", "instruction_file")
PATH_KEYS = ("seed_part", "instruction_file")

VALID_TASK = """\
task_id = "plate_edit"
part_id = "plt0001"
name = "Widen the holes of the plate"
description = "Widen the two through holes of the plate to 12 mm."
seed_part = "seed/plt0001_plate.py"
instruction_file = "instruction.md"
"""

LAZY_CHECK = (
    "import sys, aturb.evals.edit_task; "
    "bad=[m for m in ('build123d','OCP','numpy','scipy','sklearn',"
    "'aturb.verify') if m in sys.modules]; "
    "print('lazy check forbidden:', bad); assert not bad"
)


def _task_folder(tmp_path: Path, text: str = VALID_TASK) -> Path:
    """Write a task folder with its files and return the folder."""
    folder = tmp_path / TASK_ID
    (folder / "seed").mkdir(parents=True, exist_ok=True)
    (folder / "seed" / "plt0001_plate.py").write_text(
        "# the starting part\n", encoding="utf-8")
    (folder / "instruction.md").write_text(
        "Widen the two through holes to 12 mm.\n", encoding="utf-8")
    (folder / "edit_task.toml").write_text(text, encoding="utf-8")
    return folder


def _rewrite(text: str, key: str, literal: str | None) -> str:
    """Return the task file text with one key removed or set to a raw value."""
    lines = [line for line in text.splitlines()
             if not line.startswith(f"{key} =")]
    if literal is not None:
        lines.append(f"{key} = {literal}")
    return "\n".join(lines) + "\n"


def _write_task_file(folder: Path, text: str) -> None:
    """Replace the task file of a task folder."""
    (folder / "edit_task.toml").write_text(text, encoding="utf-8")


def test_a_valid_task_loads(tmp_path):
    """A task file with the six keys loads into an edit task."""
    folder = _task_folder(tmp_path)

    task = load_edit_task(folder)

    assert task == EditTask(
        task_id="plate_edit",
        part_id="plt0001",
        name="Widen the holes of the plate",
        description="Widen the two through holes of the plate to 12 mm.",
        seed_part=(folder / "seed" / "plt0001_plate.py").resolve(),
        instruction_file=(folder / "instruction.md").resolve(),
        task_dir=folder.resolve(),
    )


def test_the_task_is_frozen(tmp_path):
    """An edit task cannot be changed after it is loaded."""
    task = load_edit_task(_task_folder(tmp_path))

    with pytest.raises(dataclasses.FrozenInstanceError):
        task.task_id = "other_task"


def test_the_error_is_a_value_error():
    """The error of the loader is a ValueError, like the other eval loaders."""
    assert issubclass(EditTaskError, ValueError)


@pytest.mark.parametrize("key", REQUIRED_KEYS)
def test_a_missing_key_raises(tmp_path, key):
    """A task file without every key is refused, and the key is named."""
    folder = _task_folder(tmp_path, _rewrite(VALID_TASK, key, None))

    with pytest.raises(EditTaskError) as excinfo:
        load_edit_task(folder)

    assert key in str(excinfo.value)


def test_an_unknown_key_raises(tmp_path):
    """A task file with a key the schema does not know is refused."""
    folder = _task_folder(
        tmp_path, VALID_TASK + 'expect_file = "expect/plt0001.toml"\n')

    with pytest.raises(EditTaskError) as excinfo:
        load_edit_task(folder)

    assert "expect_file" in str(excinfo.value)


@pytest.mark.parametrize("key", REQUIRED_KEYS)
@pytest.mark.parametrize("literal", ['""', '"   "', "42", "true", "[]"])
def test_a_bad_value_raises(tmp_path, key, literal):
    """A value that is not a non-empty text is refused, and the key is named."""
    folder = _task_folder(tmp_path, _rewrite(VALID_TASK, key, literal))

    with pytest.raises(EditTaskError) as excinfo:
        load_edit_task(folder)

    assert key in str(excinfo.value)


def test_a_task_id_that_differs_from_the_folder_raises(tmp_path):
    """A task file whose task ID is not the folder name is refused."""
    folder = _task_folder(
        tmp_path, _rewrite(VALID_TASK, "task_id", '"other_task"'))

    with pytest.raises(EditTaskError) as excinfo:
        load_edit_task(folder)

    assert "task_id" in str(excinfo.value)


@pytest.mark.parametrize("key", PATH_KEYS)
def test_an_escaping_path_raises(tmp_path, key):
    """A path that leaves the task folder is refused, and the key is named."""
    folder = _task_folder(tmp_path, _rewrite(
        VALID_TASK, key, '"../escape.py"'))

    with pytest.raises(EditTaskError) as excinfo:
        load_edit_task(folder)

    assert key in str(excinfo.value)


@pytest.mark.parametrize("key", PATH_KEYS)
def test_an_absolute_path_raises(tmp_path, key):
    """An absolute path is refused even when it points inside the folder."""
    folder = _task_folder(tmp_path)
    target = (folder / "seed" / "plt0001_plate.py").resolve()
    _write_task_file(folder, _rewrite(VALID_TASK, key, f"'{target}'"))

    with pytest.raises(EditTaskError) as excinfo:
        load_edit_task(folder)

    assert key in str(excinfo.value)


@pytest.mark.parametrize("key", PATH_KEYS)
@pytest.mark.parametrize("literal", ['"/seed/part.py"', '"\\\\seed\\\\part.py"'])
def test_a_rooted_path_raises(tmp_path, key, literal):
    """A rooted path without a drive is refused, and the key is named."""
    folder = _task_folder(tmp_path, _rewrite(VALID_TASK, key, literal))

    with pytest.raises(EditTaskError) as excinfo:
        load_edit_task(folder)

    assert key in str(excinfo.value)


def test_a_missing_seed_part_raises(tmp_path):
    """A task whose starting part is missing is refused."""
    folder = _task_folder(tmp_path)
    (folder / "seed" / "plt0001_plate.py").unlink()

    with pytest.raises(EditTaskError) as excinfo:
        load_edit_task(folder)

    assert "seed_part" in str(excinfo.value)


def test_a_missing_instruction_file_raises(tmp_path):
    """A task whose instruction file is missing is refused."""
    folder = _task_folder(tmp_path)
    (folder / "instruction.md").unlink()

    with pytest.raises(EditTaskError) as excinfo:
        load_edit_task(folder)

    assert "instruction_file" in str(excinfo.value)


def test_a_missing_task_file_raises(tmp_path):
    """A task folder without an edit task file cannot be loaded."""
    folder = _task_folder(tmp_path)
    (folder / "edit_task.toml").unlink()

    with pytest.raises(EditTaskError):
        load_edit_task(folder)


def test_malformed_toml_raises(tmp_path):
    """A task file that is not valid TOML is refused."""
    folder = _task_folder(tmp_path, 'task_id = "plate_edit\n')

    with pytest.raises(EditTaskError):
        load_edit_task(folder)


def test_the_module_is_lazy():
    """Importing the loader pulls in no heavy dependency."""
    result = subprocess.run(
        [sys.executable, "-c", LAZY_CHECK],
        capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "lazy check forbidden: []" in result.stdout
