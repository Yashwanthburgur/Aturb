"""Read the chain task file of one multi-step edit chain folder.

A chain is a folder with a chain file, a starting part and an ordered list of
step folders. Every step folder holds the instruction of that step and the
expected values of the part after that step. The chain file holds the metadata
of the chain: the chain ID, the part ID the chain edits, a name, a description,
the starting part and the ordered steps. The chain ID must equal the folder
name, and the loader stays lazy: it imports only the standard library and the
path helpers of the workspace.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from aturb.workspace.paths import PathEscapeError, resolve_inside

CHAIN_TASK_FILE_NAME = "chain.toml"
INSTRUCTION_FILE_NAME = "instruction.md"
EXPECTED_EDIT_FILE_NAME = "expected_edit.toml"

REQUIRED_KEYS = ("chain_id", "part_id", "name", "description",
                 "seed_part", "steps")


class ChainTaskError(ValueError):
    """Raised when a chain task file cannot be read or is not usable."""


@dataclass(frozen=True)
class ChainStep:
    """One step of a chain; ``expected_file`` need not exist before generation.

    ``expect_like`` is empty for an ordinary step. When it names ``seed`` or a
    strictly earlier step of the same chain, the step is a round trip: its
    expectations are the geometric facts of that earlier state, so the step
    passes only when the part returns to it.
    """

    step_id: str
    step_dir: Path
    instruction_file: Path
    expected_file: Path
    expect_like: str = ""


@dataclass(frozen=True)
class ChainTask:
    """What the chain task file says; ``steps`` keeps the order of the file."""

    chain_id: str
    part_id: str
    name: str
    description: str
    seed_part: Path
    steps: tuple[ChainStep, ...]
    chain_dir: Path


def load_chain_task(chain_dir: Path) -> ChainTask:
    """Load the chain task file of one chain folder.

    A missing file, a file that is not valid TOML, a missing key, an unknown
    key, a value that is not a non-empty text, a ``chain_id`` that is not the
    folder name, a seed part that is not a relative path to an existing file
    inside the chain folder, or a step that is not a relative path to an
    existing step folder with an instruction file raises ``ChainTaskError``.
    """
    chain_dir = Path(chain_dir)
    try:
        path = resolve_inside(chain_dir, CHAIN_TASK_FILE_NAME)
    except PathEscapeError as exc:
        raise ChainTaskError(
            f"the chain task file is outside the chain folder: {exc}") from exc
    if not path.is_file():
        raise ChainTaskError(f"the chain task file {path} does not exist")
    try:
        with path.open("rb") as handle:
            raw = tomllib.load(handle)
    except OSError as exc:
        raise ChainTaskError(
            f"cannot read the chain task file {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ChainTaskError(
            f"invalid TOML in the chain task file {path}: {exc}") from exc
    return _chain(raw, chain_dir, path)


def _chain(raw: dict, chain_dir: Path, path: Path) -> ChainTask:
    """Check the chain task file and return the chain it describes."""
    missing = [key for key in REQUIRED_KEYS if key not in raw]
    if missing:
        raise ChainTaskError(
            f"chain task file {path} is missing key(s): {', '.join(missing)}")
    unknown = sorted(set(raw) - set(REQUIRED_KEYS))
    if unknown:
        raise ChainTaskError(
            f"chain task file {path} has unknown key(s): {', '.join(unknown)}")

    values = {key: _text(raw[key], key) for key in REQUIRED_KEYS
              if key != "steps"}
    folder = Path(chain_dir).resolve().name
    if values["chain_id"] != folder:
        raise ChainTaskError(
            f"chain_id {values['chain_id']!r} does not match the chain folder "
            f"{folder!r}")
    return ChainTask(
        chain_id=values["chain_id"],
        part_id=values["part_id"],
        name=values["name"],
        description=values["description"],
        seed_part=_inside_file(chain_dir, values["seed_part"], "seed_part"),
        steps=_steps(chain_dir, raw["steps"]),
        chain_dir=Path(chain_dir).resolve(),
    )


def _steps(chain_dir: Path, raw_steps: object) -> tuple[ChainStep, ...]:
    """Return the steps of a chain, in the order of the chain file."""
    if not isinstance(raw_steps, list):
        raise ChainTaskError(
            "the chain task file key 'steps' must be a list of step folders")
    if not raw_steps:
        raise ChainTaskError(
            "the chain task file key 'steps' must hold at least one step")
    steps: list[ChainStep] = []
    seen: set[str] = set()
    for entry in raw_steps:
        name, expect_like = _step_entry(entry)
        if name in seen:
            raise ChainTaskError(
                f"the chain task file key 'steps' holds the step {name!r} twice")
        seen.add(name)
        step_dir = _inside_dir(chain_dir, name, "steps")
        instruction = step_dir / INSTRUCTION_FILE_NAME
        if not instruction.is_file():
            raise ChainTaskError(
                f"the step {step_dir.name!r} has no instruction file {instruction}")
        steps.append(ChainStep(
            step_id=step_dir.name,
            step_dir=step_dir,
            instruction_file=instruction.resolve(),
            expected_file=(step_dir / EXPECTED_EDIT_FILE_NAME).resolve(),
            expect_like=expect_like,
        ))
    _validate_expect_like(steps)
    return tuple(steps)


def _step_entry(entry: object) -> tuple[str, str]:
    """Return the folder name and the expect_like reference of one step entry.

    An entry is either the folder name itself or a table with a ``step`` key
    and an optional ``expect_like`` key.
    """
    if isinstance(entry, str):
        return _text(entry, "steps"), ""
    if not isinstance(entry, dict):
        raise ChainTaskError(
            "the chain task file key 'steps' must hold step folder names or "
            "tables with a 'step' key")
    unknown = sorted(set(entry) - {"step", "expect_like"})
    if unknown:
        raise ChainTaskError(
            f"a step of the chain task file has unknown key(s): {', '.join(unknown)}")
    if "step" not in entry:
        raise ChainTaskError(
            "a step of the chain task file is missing the key 'step'")
    name = _text(entry["step"], "step")
    expect_like = entry.get("expect_like", "")
    if not isinstance(expect_like, str):
        raise ChainTaskError(
            "the chain task file key 'expect_like' must be a string")
    return name, expect_like.strip()


def _validate_expect_like(steps: list[ChainStep]) -> None:
    """Check that every expect_like reference names an earlier state.

    A reference may name the seed or a strictly earlier step of the chain. An
    unknown name, a self-reference and a forward reference are all refused.
    """
    seen: set[str] = set()
    for step in steps:
        ref = step.expect_like
        if ref:
            if ref == step.step_id:
                raise ChainTaskError(
                    f"the step {step.step_id!r} refers to itself in 'expect_like'")
            if ref != "seed" and ref not in seen:
                raise ChainTaskError(
                    f"the step {step.step_id!r} refers to the unknown or later "
                    f"state {ref!r} in 'expect_like'")
        seen.add(step.step_id)


def _text(value: object, key: str) -> str:
    """Return a value as non-empty text, or raise when it is not text."""
    if not isinstance(value, str):
        raise ChainTaskError(
            f"the chain task file key {key!r} must be a string")
    if not value.strip():
        raise ChainTaskError(
            f"the chain task file key {key!r} must not be empty")
    return value.strip()


def _inside_file(chain_dir: Path, raw_rel: str, key: str) -> Path:
    """Return the resolved path of a relative file inside the chain folder."""
    resolved = _resolve_rel(chain_dir, raw_rel, key)
    if not resolved.is_file():
        raise ChainTaskError(
            f"the chain task file key {key!r} names a file that does not "
            f"exist: {resolved}")
    return resolved


def _inside_dir(chain_dir: Path, raw_rel: str, key: str) -> Path:
    """Return the resolved path of a relative folder inside the chain folder."""
    resolved = _resolve_rel(chain_dir, raw_rel, key)
    if resolved == Path(chain_dir).resolve():
        raise ChainTaskError(
            f"the chain task file key {key!r} must not name the chain folder")
    if not resolved.is_dir():
        raise ChainTaskError(
            f"the chain task file key {key!r} names a folder that does not "
            f"exist: {resolved}")
    return resolved


def _resolve_rel(chain_dir: Path, raw_rel: str, key: str) -> Path:
    """Return the resolved path of a relative path inside the chain folder."""
    if _is_rooted(raw_rel):
        raise ChainTaskError(
            f"the chain task file key {key!r} must be a relative path inside "
            "the chain folder")
    try:
        return resolve_inside(chain_dir, raw_rel)
    except PathEscapeError as exc:
        raise ChainTaskError(
            f"the chain task file key {key!r} points outside the chain folder: "
            f"{exc}") from exc


def _is_rooted(raw_rel: str) -> bool:
    """True when a path is absolute, anchored or starts with a separator."""
    candidate = Path(raw_rel)
    return (candidate.is_absolute() or bool(candidate.anchor)
            or raw_rel.startswith(("/", "\\")))
