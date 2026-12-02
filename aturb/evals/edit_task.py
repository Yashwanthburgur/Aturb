"""Read the edit task file of one single-part edit task folder.

An edit task is a folder with an edit task file, a starting part, an
instruction and the expected values of the finished part. The edit task file
holds the metadata of the task: the task ID, the part ID the task edits, a
name, a description, the starting part and the instruction file.

The task ID and the part ID are two different things. The task ID names the
task and must equal the name of the task folder. The part ID names the part
the task edits; it is never derived from the task ID.

The loader stays lazy: it imports the standard library and the path helpers of
the workspace only, so reading a task never pulls in a heavy dependency.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from aturb.workspace.paths import PathEscapeError, resolve_inside

EDIT_TASK_FILE_NAME = "edit_task.toml"

REQUIRED_KEYS = ("task_id", "part_id", "name", "description",
                 "seed_part", "instruction_file")


class EditTaskError(ValueError):
    """Raised when an edit task file cannot be read or is not usable."""


@dataclass(frozen=True)
class EditTask:
    """What the edit task file of one task folder says.

    ``seed_part`` and ``instruction_file`` are the resolved paths of the two
    files of the task, and ``task_dir`` is the resolved folder that holds
    them. Every path is absolute and inside the task folder.
    """

    task_id: str
    part_id: str
    name: str
    description: str
    seed_part: Path
    instruction_file: Path
    task_dir: Path


def load_edit_task(task_dir: Path) -> EditTask:
    """Load the edit task file of one task folder.

    The edit task file is ``<task_dir>/edit_task.toml``, resolved inside the
    task folder. A missing file, a file that is not valid TOML, a missing key,
    an unknown key, a value that is not a non-empty text, a ``task_id`` that is
    not the folder name, or a path that is not a relative path to an existing
    file inside the task folder raises ``EditTaskError``.
    """
    task_dir = Path(task_dir)
    path = _edit_task_file(task_dir)
    try:
        with path.open("rb") as handle:
            raw = tomllib.load(handle)
    except OSError as exc:
        raise EditTaskError(
            f"cannot read the edit task file {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise EditTaskError(
            f"invalid TOML in the edit task file {path}: {exc}") from exc
    return _task(raw, task_dir, path)


def _edit_task_file(task_dir: Path) -> Path:
    """Return the edit task file of a task folder, resolved inside it."""
    try:
        path = resolve_inside(task_dir, EDIT_TASK_FILE_NAME)
    except PathEscapeError as exc:
        raise EditTaskError(
            f"the edit task file is outside the task folder: {exc}") from exc
    if not path.is_file():
        raise EditTaskError(f"the edit task file {path} does not exist")
    return path


def _task(raw: dict, task_dir: Path, path: Path) -> EditTask:
    """Check the edit task file and return the task it describes."""
    missing = [key for key in REQUIRED_KEYS if key not in raw]
    if missing:
        raise EditTaskError(
            f"edit task file {path} is missing key(s): {', '.join(missing)}")
    unknown = sorted(set(raw) - set(REQUIRED_KEYS))
    if unknown:
        raise EditTaskError(
            f"edit task file {path} has unknown key(s): {', '.join(unknown)}")

    values = {key: _text(raw[key], key) for key in REQUIRED_KEYS}
    folder = Path(task_dir).resolve().name
    if values["task_id"] != folder:
        raise EditTaskError(
            f"task_id {values['task_id']!r} does not match the task folder "
            f"{folder!r}")
    return EditTask(
        task_id=values["task_id"],
        part_id=values["part_id"],
        name=values["name"],
        description=values["description"],
        seed_part=_inside_file(task_dir, values["seed_part"], "seed_part"),
        instruction_file=_inside_file(
            task_dir, values["instruction_file"], "instruction_file"),
        task_dir=Path(task_dir).resolve(),
    )


def _text(value: object, key: str) -> str:
    """Return a value as non-empty text, or raise when it is not text."""
    if not isinstance(value, str):
        raise EditTaskError(f"the edit task file key {key!r} must be a string")
    if not value.strip():
        raise EditTaskError(
            f"the edit task file key {key!r} must not be empty")
    return value.strip()


def _inside_file(task_dir: Path, raw_rel: str, key: str) -> Path:
    """Return the resolved path of a relative file inside the task folder.

    The path must be relative, must stay inside the task folder and must name
    a file that exists.
    """
    if _is_rooted(raw_rel):
        raise EditTaskError(
            f"the edit task file key {key!r} must be a relative path inside "
            "the task folder")
    try:
        resolved = resolve_inside(task_dir, raw_rel)
    except PathEscapeError as exc:
        raise EditTaskError(
            f"the edit task file key {key!r} points outside the task folder: "
            f"{exc}") from exc
    if not resolved.is_file():
        raise EditTaskError(
            f"the edit task file key {key!r} names a file that does not "
            f"exist: {resolved}")
    return resolved


def _is_rooted(raw_rel: str) -> bool:
    """True when a path is absolute, anchored or starts with a separator.

    A path that starts with a separator is rooted on Windows even when
    ``Path.is_absolute()`` says otherwise, so the leading separator is checked
    on its own.
    """
    candidate = Path(raw_rel)
    return (candidate.is_absolute() or bool(candidate.anchor)
            or raw_rel.startswith(("/", "\\")))
