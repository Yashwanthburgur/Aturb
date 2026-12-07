"""Tests for the generator of the expected values of a multi-step edit chain.

The generator builds the oracle part of every step through the stub pack,
measures the exported STEP and writes the expectation file of the step. The
parameters of a step are compared with the part that came before it, so a step
that changes nothing is a step that changes nothing.
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

import pytest

from aturb.evals.chain_task import load_chain_task

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from make_chain_expectations import (  # noqa: E402
    CHAIN_GENERATED_HEADER,
    main,
    make_chain_expectations,
)

CHAIN_ID = "plate_chain"
PART_ID = "plt0001"
PART_NAME = "plt0001_plate.stub"
STEP_IDS = ("step_01", "step_02", "step_03")


def _source(length: int, width: int, thick: int) -> str:
    """Return a part source with the three parameters of the plate."""
    return (f"# --- PARAMS ---\nLENGTH = {length}\nWIDTH = {width}\n"
            f"THICK = {thick}\n# --- END PARAMS ---\n")


SEED_SOURCE = _source(100, 50, 5)
STEP_01_SOURCE = _source(100, 50, 8)
STEP_02_SOURCE = _source(120, 50, 8)
STEP_03_SOURCE = _source(120, 60, 8)

FAILING_SOURCE = "# STUB: fail=syntax_error\n"

CHAIN_FILE = """\
chain_id = "plate_chain"
part_id = "plt0001"
name = "Three step plate chain"
description = "Make the plate thicker, then longer, then wider."
seed_part = "seed/plt0001_plate.stub"
steps = ["step_01", "step_02", "step_03"]
"""

CONFIG_FILE = """\
active_pack = "stub"

[timeouts]
build_s = 60
"""


def _chain_folder(tmp_path: Path, step_02_source: str = STEP_02_SOURCE) -> Path:
    """Write a complete three step chain folder and return it."""
    folder = tmp_path / CHAIN_ID
    (folder / "seed").mkdir(parents=True, exist_ok=True)
    (folder / "seed" / PART_NAME).write_text(SEED_SOURCE, encoding="utf-8")
    sources = {"step_01": STEP_01_SOURCE, "step_02": step_02_source,
               "step_03": STEP_03_SOURCE}
    for step_id, source in sources.items():
        step_dir = folder / step_id
        (step_dir / "oracle").mkdir(parents=True, exist_ok=True)
        (step_dir / "instruction.md").write_text(
            "Do the step.\n", encoding="utf-8")
        (step_dir / "oracle" / PART_NAME).write_text(source, encoding="utf-8")
    (folder / "chain.toml").write_text(CHAIN_FILE, encoding="utf-8")
    return folder


def _config(tmp_path: Path) -> Path:
    """Write a configuration that uses the stub pack and return it."""
    path = tmp_path / "aturb.toml"
    path.write_text(CONFIG_FILE, encoding="utf-8")
    return path


def _expected(folder: Path, step_id: str) -> dict:
    """Read the expectation file of one step of a chain."""
    with (folder / step_id / "expected_edit.toml").open("rb") as handle:
        return tomllib.load(handle)


def test_the_expectation_files_are_written(tmp_path):
    """The generator writes one expectation file per step of the chain."""
    folder = _chain_folder(tmp_path)

    written = make_chain_expectations(folder, config_path=_config(tmp_path))

    assert [path.name for path in written] == ["expected_edit.toml"] * 3
    assert [path.parent.name for path in written] == list(STEP_IDS)
    for step_id in STEP_IDS:
        assert (folder / step_id / "expected_edit.toml").is_file()


def test_the_expectation_files_carry_the_chain_header(tmp_path):
    """Every expectation file starts with the generated chain header."""
    folder = _chain_folder(tmp_path)

    make_chain_expectations(folder, config_path=_config(tmp_path))

    for step_id in STEP_IDS:
        text = (folder / step_id / "expected_edit.toml").read_text(
            encoding="utf-8")
        assert text.startswith(CHAIN_GENERATED_HEADER)
        assert tomllib.loads(text)["part_id"] == PART_ID


def test_the_first_step_is_compared_with_the_seed(tmp_path):
    """The first step is compared with the seed part."""
    folder = _chain_folder(tmp_path)

    make_chain_expectations(folder, config_path=_config(tmp_path))

    expected = _expected(folder, "step_01")
    assert expected["changed_params"] == {"THICK": "8"}
    assert expected["unchanged_params"] == ["LENGTH", "WIDTH"]


def test_the_second_step_is_compared_with_the_first_step(tmp_path):
    """The second step is compared with the oracle of the first step."""
    folder = _chain_folder(tmp_path)

    make_chain_expectations(folder, config_path=_config(tmp_path))

    expected = _expected(folder, "step_02")
    assert expected["changed_params"] == {"LENGTH": "120"}
    assert expected["unchanged_params"] == ["THICK", "WIDTH"]


def test_the_third_step_is_compared_with_the_second_step(tmp_path):
    """The third step is compared with the oracle of the second step."""
    folder = _chain_folder(tmp_path)

    make_chain_expectations(folder, config_path=_config(tmp_path))

    expected = _expected(folder, "step_03")
    assert expected["changed_params"] == {"WIDTH": "60"}
    assert expected["unchanged_params"] == ["LENGTH", "THICK"]


def test_the_command_line_writes_the_expectation_files(tmp_path, capsys):
    """The command line writes every file and prints where they went."""
    folder = _chain_folder(tmp_path)

    code = main([str(folder), "--config", str(_config(tmp_path))])

    assert code == 0
    out = capsys.readouterr().out
    for step_id in STEP_IDS:
        assert str(folder / step_id / "expected_edit.toml") in out


def test_a_missing_oracle_fails_before_anything_is_written(tmp_path, capsys):
    """A chain with a missing oracle is refused before any file is written."""
    folder = _chain_folder(tmp_path)
    (folder / "step_02" / "oracle" / PART_NAME).unlink()

    code = main([str(folder), "--config", str(_config(tmp_path))])

    assert code == 2
    assert "oracle/" in capsys.readouterr().err
    for step_id in STEP_IDS:
        assert not (folder / step_id / "expected_edit.toml").exists()


def test_a_failing_oracle_build_exits_one(tmp_path, capsys):
    """An oracle that does not build is a build failure of the command line."""
    folder = _chain_folder(tmp_path, FAILING_SOURCE)

    code = main([str(folder), "--config", str(_config(tmp_path))])

    assert code == 1
    assert "error:" in capsys.readouterr().err
    assert not (folder / "step_02" / "expected_edit.toml").exists()


def test_a_failing_oracle_build_writes_no_file_for_that_step(tmp_path):
    """The generator raises and writes no expectation file for a broken step."""
    folder = _chain_folder(tmp_path, FAILING_SOURCE)

    with pytest.raises(RuntimeError) as excinfo:
        make_chain_expectations(folder, config_path=_config(tmp_path))

    assert "step_02" in str(excinfo.value)
    assert not (folder / "step_02" / "expected_edit.toml").exists()


def test_a_malformed_chain_is_refused(tmp_path):
    """A chain that cannot be loaded is refused by the generator."""
    folder = _chain_folder(tmp_path)
    (folder / "chain.toml").unlink()

    with pytest.raises(ValueError):
        make_chain_expectations(folder, config_path=_config(tmp_path))


def test_the_chain_loads_after_the_generation(tmp_path):
    """The chain loads once the expectation files are there."""
    folder = _chain_folder(tmp_path)

    make_chain_expectations(folder, config_path=_config(tmp_path))

    chain = load_chain_task(folder)
    assert [step.step_id for step in chain.steps] == list(STEP_IDS)
    assert all(step.expected_file.is_file() for step in chain.steps)


def _round_trip_folder(tmp_path: Path, expect_like: str,
                       copy_source: str | None = None) -> Path:
    """Write a chain whose third step refers to an earlier state.

    The third step has no oracle folder unless ``copy_source`` is given, in
    which case that source is written as its oracle copy.
    """
    folder = tmp_path / CHAIN_ID
    (folder / "seed").mkdir(parents=True, exist_ok=True)
    (folder / "seed" / PART_NAME).write_text(SEED_SOURCE, encoding="utf-8")
    sources = {"step_01": STEP_01_SOURCE, "step_02": STEP_02_SOURCE}
    for step_id, source in sources.items():
        step_dir = folder / step_id
        (step_dir / "oracle").mkdir(parents=True, exist_ok=True)
        (step_dir / "instruction.md").write_text(
            "Do the step.\n", encoding="utf-8")
        (step_dir / "oracle" / PART_NAME).write_text(source, encoding="utf-8")
    step_dir = folder / "step_03"
    step_dir.mkdir(parents=True, exist_ok=True)
    (step_dir / "instruction.md").write_text("Revert.\n", encoding="utf-8")
    if copy_source is not None:
        (step_dir / "oracle").mkdir(parents=True, exist_ok=True)
        (step_dir / "oracle" / PART_NAME).write_text(
            copy_source, encoding="utf-8")
    (folder / "chain.toml").write_text(
        CHAIN_FILE.replace(
            'steps = ["step_01", "step_02", "step_03"]',
            'steps = ["step_01", "step_02", '
            f'{{step = "step_03", expect_like = "{expect_like}"}}]'),
        encoding="utf-8")
    return folder


def test_an_expect_like_seed_step_inherits_the_seed(tmp_path):
    """A round trip to the seed needs no oracle of its own."""
    folder = _round_trip_folder(tmp_path, "seed")

    make_chain_expectations(folder, config_path=_config(tmp_path))

    expected = _expected(folder, "step_03")
    assert expected["changed_params"] == {"LENGTH": "100", "THICK": "5"}
    assert expected["unchanged_params"] == ["WIDTH"]


def test_an_expect_like_step_inherits_the_referenced_step(tmp_path):
    """A round trip to an earlier step needs no oracle of its own."""
    folder = _round_trip_folder(tmp_path, "step_01")

    make_chain_expectations(folder, config_path=_config(tmp_path))

    expected = _expected(folder, "step_03")
    assert expected["changed_params"] == {"LENGTH": "100"}
    assert expected["unchanged_params"] == ["THICK", "WIDTH"]
    assert expected["volume_mm3"] == _expected(folder, "step_01")["volume_mm3"]


def test_an_expect_like_step_with_a_matching_copy_passes(tmp_path):
    """An oracle copy that matches the referenced state is accepted."""
    folder = _round_trip_folder(tmp_path, "step_01", STEP_01_SOURCE)

    make_chain_expectations(folder, config_path=_config(tmp_path))

    expected = _expected(folder, "step_03")
    assert expected["changed_params"] == {"LENGTH": "100"}


def test_an_expect_like_step_with_a_diverging_copy_is_refused(tmp_path):
    """An oracle copy that diverges from the referenced state is refused."""
    folder = _round_trip_folder(tmp_path, "step_01", STEP_03_SOURCE)

    with pytest.raises(ValueError) as excinfo:
        make_chain_expectations(folder, config_path=_config(tmp_path))

    assert "step_03" in str(excinfo.value)
    assert not (folder / "step_03" / "expected_edit.toml").exists()
