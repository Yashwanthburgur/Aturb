"""Tests for the generator of a parameter edit chain.

The generator writes the chain folder and the oracles; the expectation files
are skipped, so the tests never need a design system.
"""

from __future__ import annotations

import difflib
import sys
import tomllib
from pathlib import Path

import pytest

from aturb.evals.chain_task import load_chain_task

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from make_param_chain import main, make_param_chain  # noqa: E402

PART_ID = "plt0001"
PART_NAME = "plt0001_plate.stub"

SEED_SOURCE = (
    "# Units: millimetres\n# --- PARAMS ---\n"
    "LENGTH_MM = 120.0\nWIDTH_MM = 60.0\nTHICKNESS_MM = 5.0\n"
    "# --- END PARAMS ---\n")

PARAM_SPEC = """\
part_id = "plt0001"
name = "Plate chain"
description = "Three parameter edits."

[[steps]]
instruction = "Lengthen the plate"
params = {LENGTH_MM = 130.0}

[[steps]]
instruction = "Widen the plate"
params = {WIDTH_MM = 70.0}

[[steps]]
instruction = "Thicken the plate"
params = {THICKNESS_MM = 8.0}
"""

ROUND_TRIP_SPEC = """\
part_id = "plt0001"

[[steps]]
instruction = "Lengthen the plate"
params = {LENGTH_MM = 130.0}

[[steps]]
instruction = "Revert to the seed"
expect_like = "seed"
"""

MISSING_PARAM_SPEC = """\
part_id = "plt0001"

[[steps]]
instruction = "Lengthen the plate"
params = {NOPE_MM = 130.0}
"""

HAND_WRITTEN_SPEC = """\
part_id = "plt0001"

[[steps]]
instruction = "Add a custom feature"
oracle_file = "oracles/custom.stub"
"""

FORWARD_SPEC = """\
part_id = "plt0001"

[[steps]]
instruction = "Lengthen the plate"
params = {LENGTH_MM = 130.0}

[[steps]]
instruction = "Revert to a later state"
expect_like = "step_03"

[[steps]]
instruction = "Widen the plate"
params = {WIDTH_MM = 70.0}
"""


def _seed(tmp_path: Path) -> Path:
    """Write the starting part and return its path."""
    seed = tmp_path / "seed" / PART_NAME
    seed.parent.mkdir(parents=True, exist_ok=True)
    seed.write_text(SEED_SOURCE, encoding="utf-8")
    return seed


def _spec(tmp_path: Path, text: str) -> Path:
    """Write a spec file and return its path."""
    spec = tmp_path / "spec.toml"
    spec.write_text(text, encoding="utf-8")
    return spec


def _oracle(chain_dir: Path, step_id: str) -> str:
    """Return the source of the oracle of one step."""
    return (chain_dir / step_id / "oracle" / PART_NAME).read_text(
        encoding="utf-8")


def _changed_lines(before: str, after: str) -> list[str]:
    """Return the lines a unified diff marks as removed or added."""
    diff = difflib.unified_diff(
        before.splitlines(), after.splitlines(), lineterm="")
    return [line for line in diff
            if line.startswith(("+", "-")) and not line.startswith(("---", "+++"))]


def test_a_parameter_chain_touches_only_the_named_param_lines(tmp_path):
    """Three parameter steps change only the lines of the named parameters."""
    seed = _seed(tmp_path)
    spec = _spec(tmp_path, PARAM_SPEC)
    chain_dir = tmp_path / "chains" / "plate_chain"

    written = make_param_chain(seed, spec, chain_dir, skip_expectations=True)

    assert len(written) == 3
    sources = [SEED_SOURCE] + [
        _oracle(chain_dir, f"step_{index:02d}") for index in (1, 2, 3)]
    for index, param in enumerate(("LENGTH_MM", "WIDTH_MM", "THICKNESS_MM")):
        changed = _changed_lines(sources[index], sources[index + 1])
        assert changed, f"no change between step {index} and {index + 1}"
        for line in changed:
            assert line[1:].startswith(f"{param} ="), line


def test_an_expect_like_step_copies_the_referenced_oracle(tmp_path):
    """A round-trip step copies the seed oracle and declares expect_like."""
    seed = _seed(tmp_path)
    spec = _spec(tmp_path, ROUND_TRIP_SPEC)
    chain_dir = tmp_path / "chains" / "plate_chain"

    make_param_chain(seed, spec, chain_dir, skip_expectations=True)

    chain = load_chain_task(chain_dir)
    assert chain.steps[0].expect_like == ""
    assert chain.steps[1].expect_like == "seed"
    assert _oracle(chain_dir, "step_02") == SEED_SOURCE
    with (chain_dir / "chain.toml").open("rb") as handle:
        raw = tomllib.load(handle)
    assert raw["steps"][1] == {"step": "step_02", "expect_like": "seed"}


def test_a_hand_written_oracle_step_is_copied(tmp_path):
    """A hand-written oracle step copies the supplied part file."""
    seed = _seed(tmp_path)
    oracle = tmp_path / "oracles" / "custom.stub"
    oracle.parent.mkdir(parents=True, exist_ok=True)
    oracle.write_text("# custom feature\n", encoding="utf-8")
    spec = _spec(tmp_path, HAND_WRITTEN_SPEC)
    chain_dir = tmp_path / "chains" / "plate_chain"

    make_param_chain(seed, spec, chain_dir, skip_expectations=True)

    assert _oracle(chain_dir, "step_01") == "# custom feature\n"
    chain = load_chain_task(chain_dir)
    assert chain.steps[0].expect_like == ""


def test_a_missing_parameter_name_fails_cleanly(tmp_path):
    """A parameter that is not in the PARAMS block is a clear error."""
    seed = _seed(tmp_path)
    spec = _spec(tmp_path, MISSING_PARAM_SPEC)
    chain_dir = tmp_path / "chains" / "plate_chain"

    with pytest.raises(ValueError) as excinfo:
        make_param_chain(seed, spec, chain_dir, skip_expectations=True)

    assert "NOPE_MM" in str(excinfo.value)


def test_a_forward_expect_like_reference_fails(tmp_path):
    """A reference to a later state is refused at generation time."""
    seed = _seed(tmp_path)
    spec = _spec(tmp_path, FORWARD_SPEC)
    chain_dir = tmp_path / "chains" / "plate_chain"

    with pytest.raises(ValueError) as excinfo:
        make_param_chain(seed, spec, chain_dir, skip_expectations=True)

    assert "expect_like" in str(excinfo.value)


def test_the_command_line_writes_the_chain(tmp_path, capsys):
    """The command line writes the chain and prints the oracle paths."""
    seed = _seed(tmp_path)
    spec = _spec(tmp_path, PARAM_SPEC)
    chain_dir = tmp_path / "chains" / "plate_chain"

    code = main([str(seed), str(spec), str(chain_dir), "--skip-expectations"])

    assert code == 0
    assert (chain_dir / "chain.toml").is_file()
    assert "step_01" in capsys.readouterr().out


def test_a_broken_spec_exits_two(tmp_path, capsys):
    """A spec that names a missing parameter exits with the code 2."""
    seed = _seed(tmp_path)
    spec = _spec(tmp_path, MISSING_PARAM_SPEC)
    chain_dir = tmp_path / "chains" / "plate_chain"

    code = main([str(seed), str(spec), str(chain_dir), "--skip-expectations"])

    assert code == 2
    assert "NOPE_MM" in capsys.readouterr().err


CONFIG_FILE = """\
active_pack = "stub"

[timeouts]
build_s = 60
"""


def test_the_expectations_are_generated_when_not_skipped(tmp_path):
    """Without --skip-expectations the oracles are built into expectations."""
    seed = _seed(tmp_path)
    spec = _spec(tmp_path, ROUND_TRIP_SPEC)
    chain_dir = tmp_path / "chains" / "plate_chain"
    config = tmp_path / "aturb.toml"
    config.write_text(CONFIG_FILE, encoding="utf-8")

    make_param_chain(seed, spec, chain_dir, config_path=config)

    for step_id in ("step_01", "step_02"):
        assert (chain_dir / step_id / "expected_edit.toml").is_file()
    expected = tomllib.loads(
        (chain_dir / "step_02" / "expected_edit.toml").read_text(
            encoding="utf-8"))
    assert expected["changed_params"] == {"LENGTH_MM": "120.0"}
    assert expected["unchanged_params"] == ["THICKNESS_MM", "WIDTH_MM"]
