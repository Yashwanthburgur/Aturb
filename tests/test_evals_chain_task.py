"""Tests for the chain task file loader.

The loader is the gate in front of a multi-step edit chain. It refuses a chain
file that cannot be trusted, it keeps every path inside the chain folder, and it
stays lazy: reading a chain never pulls in a heavy dependency.
"""

from __future__ import annotations

import dataclasses
import subprocess
import sys
from pathlib import Path

import pytest

from aturb.evals.chain_task import ChainTaskError, load_chain_task

CHAIN_ID = "plate_chain"
REQUIRED_KEYS = ("chain_id", "part_id", "name", "description",
                 "seed_part", "steps")

VALID_CHAIN = """\
chain_id = "plate_chain"
part_id = "plt0001"
name = "Resize the plate in two steps"
description = "Make the plate thicker and then longer."
seed_part = "seed/plt0001_plate.py"
steps = ["step_01", "step_02"]
"""

LAZY_CHECK = (
    "import sys, aturb.evals.chain_task; "
    "bad=[m for m in ('build123d','OCP','numpy','scipy','sklearn',"
    "'aturb.verify') if m in sys.modules]; "
    "print('lazy check forbidden:', bad); assert not bad"
)


def _rewrite(text: str, key: str, literal: str | None) -> str:
    """Return the chain file text with one key removed or set to a raw value."""
    lines = [line for line in text.splitlines()
             if not line.startswith(f"{key} =")]
    if literal is not None:
        lines.append(f"{key} = {literal}")
    return "\n".join(lines) + "\n"


def _without(key: str) -> str:
    """Return the chain file text without one key."""
    return _rewrite(VALID_CHAIN, key, None)


def _with(key: str, literal: str) -> str:
    """Return the chain file text with one key set to a raw value."""
    return _rewrite(VALID_CHAIN, key, literal)


def _chain_folder(tmp_path: Path, text: str = VALID_CHAIN) -> Path:
    """Write a chain folder with its files and return the folder."""
    folder = tmp_path / CHAIN_ID
    (folder / "seed").mkdir(parents=True, exist_ok=True)
    (folder / "seed" / "plt0001_plate.py").write_text(
        "# the starting part\n", encoding="utf-8")
    for step in ("step_01", "step_02"):
        step_dir = folder / step
        step_dir.mkdir(parents=True, exist_ok=True)
        (step_dir / "instruction.md").write_text(
            "Do the step.\n", encoding="utf-8")
    (folder / "chain.toml").write_text(text, encoding="utf-8")
    return folder


MALFORMED = (
    ("missing_chain_id", _without("chain_id"), "chain_id"),
    ("missing_part_id", _without("part_id"), "part_id"),
    ("missing_name", _without("name"), "name"),
    ("missing_description", _without("description"), "description"),
    ("missing_seed_part", _without("seed_part"), "seed_part"),
    ("missing_steps", _without("steps"), "steps"),
    ("unknown_key", VALID_CHAIN + 'expect_file = "x.toml"\n', "expect_file"),
    ("wrong_chain_id", _with("chain_id", '"other_chain"'), "chain_id"),
    ("empty_name", _with("name", '""'), "name"),
    ("blank_name", _with("name", '"   "'), "name"),
    ("number_name", _with("name", "42"), "name"),
    ("bool_name", _with("name", "true"), "name"),
    ("list_name", _with("name", "[]"), "name"),
    ("empty_steps", _with("steps", "[]"), "steps"),
    ("text_steps", _with("steps", '"step_01"'), "steps"),
    ("number_steps", _with("steps", "42"), "steps"),
    ("bool_steps", _with("steps", "true"), "steps"),
    ("dot_step", _with("steps", '["."]'), "steps"),
    ("duplicate_step", _with("steps", '["step_01", "step_01"]'), "steps"),
    ("missing_step_dir", _with("steps", '["step_09"]'), "steps"),
    ("escaping_seed", _with("seed_part", '"../escape.py"'), "seed_part"),
    ("rooted_seed", _with("seed_part", '"/seed/part.py"'), "seed_part"),
    ("rooted_seed_backslash", _with("seed_part", '"\\\\seed\\\\part.py"'),
     "seed_part"),
    ("escaping_step", _with("steps", '["../step_01"]'), "steps"),
    ("rooted_step", _with("steps", '["/step_01"]'), "steps"),
    ("rooted_step_backslash", _with("steps", '["\\\\step_01"]'), "steps"),
    ("malformed_toml", 'chain_id = "plate_chain\n', "TOML"),
)


def test_a_valid_chain_loads(tmp_path):
    """A chain file with the six keys loads into a chain."""
    folder = _chain_folder(tmp_path)

    chain = load_chain_task(folder)

    assert chain.chain_id == "plate_chain"
    assert chain.part_id == "plt0001"
    assert chain.name == "Resize the plate in two steps"
    assert chain.description == "Make the plate thicker and then longer."
    assert chain.seed_part == (folder / "seed" / "plt0001_plate.py").resolve()
    assert chain.chain_dir == folder.resolve()
    assert [step.step_id for step in chain.steps] == ["step_01", "step_02"]
    assert chain.steps[0].step_dir == (folder / "step_01").resolve()
    assert chain.steps[0].instruction_file == (
        folder / "step_01" / "instruction.md").resolve()
    assert chain.steps[0].expected_file == (
        folder / "step_01" / "expected_edit.toml").resolve()


def test_the_expected_file_need_not_exist(tmp_path):
    """The expectation file of a step may be missing before it is generated."""
    folder = _chain_folder(tmp_path)

    chain = load_chain_task(folder)

    assert not chain.steps[0].expected_file.exists()


def test_the_chain_is_frozen(tmp_path):
    """A chain cannot be changed after it is loaded."""
    chain = load_chain_task(_chain_folder(tmp_path))

    with pytest.raises(dataclasses.FrozenInstanceError):
        chain.chain_id = "other_chain"


def test_the_step_is_frozen(tmp_path):
    """A step cannot be changed after it is loaded."""
    chain = load_chain_task(_chain_folder(tmp_path))

    with pytest.raises(dataclasses.FrozenInstanceError):
        chain.steps[0].step_id = "other_step"


def test_the_error_is_a_value_error():
    """The error of the loader is a ValueError, like the other eval loaders."""
    assert issubclass(ChainTaskError, ValueError)


@pytest.mark.parametrize("text,expected", [
    (text, expected) for _label, text, expected in MALFORMED])
def test_a_malformed_chain_file_raises(tmp_path, text, expected):
    """A chain file that cannot be trusted is refused, and the key is named."""
    folder = _chain_folder(tmp_path, text)

    with pytest.raises(ChainTaskError) as excinfo:
        load_chain_task(folder)

    assert expected in str(excinfo.value)


def test_a_missing_instruction_file_raises(tmp_path):
    """A step folder without an instruction file is refused."""
    folder = _chain_folder(tmp_path)
    (folder / "step_01" / "instruction.md").unlink()

    with pytest.raises(ChainTaskError) as excinfo:
        load_chain_task(folder)

    assert "instruction" in str(excinfo.value)


def test_a_missing_chain_file_raises(tmp_path):
    """A chain folder without a chain file cannot be loaded."""
    folder = _chain_folder(tmp_path)
    (folder / "chain.toml").unlink()

    with pytest.raises(ChainTaskError):
        load_chain_task(folder)


def test_an_absolute_seed_part_raises(tmp_path):
    """An absolute seed path is refused even when it points inside the folder."""
    folder = _chain_folder(tmp_path)
    target = (folder / "seed" / "plt0001_plate.py").resolve()
    (folder / "chain.toml").write_text(
        _with("seed_part", f"'{target}'"), encoding="utf-8")

    with pytest.raises(ChainTaskError) as excinfo:
        load_chain_task(folder)

    assert "seed_part" in str(excinfo.value)


def test_an_absolute_step_raises(tmp_path):
    """An absolute step path is refused even when it points inside the folder."""
    folder = _chain_folder(tmp_path)
    target = (folder / "step_01").resolve()
    (folder / "chain.toml").write_text(
        _with("steps", f"['{target}']"), encoding="utf-8")

    with pytest.raises(ChainTaskError) as excinfo:
        load_chain_task(folder)

    assert "steps" in str(excinfo.value)


def test_the_module_is_lazy():
    """Importing the loader pulls in no heavy dependency."""
    result = subprocess.run(
        [sys.executable, "-c", LAZY_CHECK],
        capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "lazy check forbidden: []" in result.stdout


def _with_steps(steps_literal: str) -> str:
    """Return the chain file text with the steps list replaced."""
    return _with("steps", steps_literal)


def test_an_expect_like_seed_reference_loads(tmp_path):
    """A step that refers to the seed is a valid round trip."""
    folder = _chain_folder(
        tmp_path, _with_steps('["step_01", {step = "step_02", expect_like = "seed"}]'))

    chain = load_chain_task(folder)

    assert chain.steps[0].expect_like == ""
    assert chain.steps[1].expect_like == "seed"


def test_an_expect_like_earlier_step_reference_loads(tmp_path):
    """A step that refers to a strictly earlier step is a valid round trip."""
    folder = _chain_folder(
        tmp_path,
        _with_steps('["step_01", {step = "step_02", expect_like = "step_01"}]'))

    chain = load_chain_task(folder)

    assert chain.steps[1].expect_like == "step_01"


def test_an_expect_like_forward_reference_is_refused(tmp_path):
    """A step that refers to a later step is refused."""
    folder = _chain_folder(
        tmp_path,
        _with_steps('[{step = "step_01", expect_like = "step_02"}, "step_02"]'))

    with pytest.raises(ChainTaskError) as excinfo:
        load_chain_task(folder)

    assert "expect_like" in str(excinfo.value)


def test_an_expect_like_self_reference_is_refused(tmp_path):
    """A step that refers to itself is refused."""
    folder = _chain_folder(
        tmp_path,
        _with_steps('[{step = "step_01", expect_like = "step_01"}, "step_02"]'))

    with pytest.raises(ChainTaskError) as excinfo:
        load_chain_task(folder)

    assert "itself" in str(excinfo.value)


def test_an_expect_like_unknown_reference_is_refused(tmp_path):
    """A step that refers to a state the chain does not hold is refused."""
    folder = _chain_folder(
        tmp_path,
        _with_steps('["step_01", {step = "step_02", expect_like = "step_09"}]'))

    with pytest.raises(ChainTaskError) as excinfo:
        load_chain_task(folder)

    assert "expect_like" in str(excinfo.value)


def test_an_expect_like_table_with_an_unknown_key_is_refused(tmp_path):
    """A step table with a key the schema does not know is refused."""
    folder = _chain_folder(
        tmp_path,
        _with_steps('[{step = "step_01", other = "x"}, "step_02"]'))

    with pytest.raises(ChainTaskError) as excinfo:
        load_chain_task(folder)

    assert "other" in str(excinfo.value)
