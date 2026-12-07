"""Tests for the command-line client of the evaluation of edit chains."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import pytest

from aturb.agent.types import ModelRequest, ModelResponse
from aturb.evals.chain_cli import add_eval_chain_parsers, run_eval_chains_command
from aturb.evals.edit_expect import format_expected_edit_toml

PART_ID = "plt0001"
CHAIN_A = "chain_a"
CHAIN_B = "chain_b"

LAZY_CHECK = (
    "import sys, aturb.evals.chain_cli; "
    "bad=[m for m in ('build123d','OCP','numpy','scipy','sklearn',"
    "'aturb.verify','aturb.evals.chain_runner','aturb.agent.edit',"
    "'aturb.agent.seed') if m in sys.modules]; "
    "print('lazy check forbidden:', bad); assert not bad")

MEASURED = {
    "volume_mm3": 35214.601837, "bbox_size_mm": [120.0, 60.0, 5.0],
    "hole_count": 2, "hole_diameters_mm": [10.0, 10.0],
    "face_types": {"cylinder": 2, "plane": 6},
}


def _source(length: float, width: float) -> str:
    """Return a part source with the two parameters of the plate."""
    return ("# Units: millimetres\n# --- PARAMS ---\n"
            f"LENGTH_MM = {length}\nWIDTH_MM = {width}\n# --- END PARAMS ---\n")


SEED_SOURCE = _source(120.0, 60.0)
ANSWER_1 = _source(130.0, 60.0)
ANSWER_2 = _source(130.0, 70.0)
DRIFTED_SOURCE = _source(120.0, 70.0)
WRONG_SOURCE = _source(140.0, 60.0)

STEP_SPECS = (
    ({"LENGTH_MM": "130.0"}, ["WIDTH_MM"]),
    ({"WIDTH_MM": "70.0"}, ["LENGTH_MM"]),
)


class _FakeClient:
    """A model client that answers with one canned candidate per call."""

    def __init__(self, answers: list[str]):
        self.answers = list(answers)
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(text=self.answers[index], input_tokens=100,
                             output_tokens=50)


class _Factory:
    """A model client factory that hands out one canned client."""

    def __init__(self, answers: list[str]):
        self.client = _FakeClient(answers)
        self.calls = 0

    def __call__(self, settings: dict) -> _FakeClient:
        self.calls += 1
        return self.client


def _chain_folder(root: Path, chain_id: str, steps: int) -> Path:
    """Write one chain folder with the given number of steps."""
    folder = root / chain_id
    (folder / "seed").mkdir(parents=True, exist_ok=True)
    (folder / "seed" / "plt0001_plate.stub").write_text(
        SEED_SOURCE, encoding="utf-8")
    for index in range(1, steps + 1):
        step_id = f"step_{index:02d}"
        step_dir = folder / step_id
        step_dir.mkdir(parents=True, exist_ok=True)
        (step_dir / "instruction.md").write_text(
            f"Make the edit of step {index}.\n", encoding="utf-8")
        changed, unchanged = STEP_SPECS[index - 1]
        (step_dir / "expected_edit.toml").write_text(
            format_expected_edit_toml(PART_ID, MEASURED, changed, unchanged),
            encoding="utf-8")
    names = ", ".join(f'"step_{index:02d}"' for index in range(1, steps + 1))
    (folder / "chain.toml").write_text(
        f'chain_id = "{chain_id}"\npart_id = "{PART_ID}"\n'
        'name = "A chain of edits"\ndescription = "Ordered edits."\n'
        'seed_part = "seed/plt0001_plate.stub"\n'
        f"steps = [{names}]\n", encoding="utf-8")
    return folder


def _chains_folder(tmp_path: Path) -> Path:
    """Write a set of two chains and return the folder of the set."""
    root = tmp_path / "chains"
    root.mkdir(parents=True, exist_ok=True)
    _chain_folder(root, CHAIN_A, 2)
    _chain_folder(root, CHAIN_B, 1)
    return root


def _args(tmp_path: Path, repeat: int = 1) -> argparse.Namespace:
    """Return the arguments of the eval-chains command."""
    return argparse.Namespace(
        chains_dir=str(tmp_path / "chains"),
        results_dir=str(tmp_path / "results"),
        repeat=repeat)


def _cfg() -> dict:
    """Return the configuration of the tests."""
    return {"active_pack": "stub", "timeouts": {"build_s": 60},
            "agent": {"model": "fake-model", "max_attempts": 1}}


def _prepare(tmp_path: Path, case: str) -> None:
    """Write the chain set of one error case."""
    if case == "missing":
        return
    if case == "empty":
        (tmp_path / "chains").mkdir(parents=True, exist_ok=True)
        return
    root = _chains_folder(tmp_path)
    if case == "broken":
        (root / CHAIN_B / "chain.toml").write_text(
            "chain_id = = broken\n", encoding="utf-8")
    elif case == "expectation":
        (root / CHAIN_B / "step_01" / "expected_edit.toml").unlink()


def test_the_parser_is_registered():
    """The eval-chains subcommand is registered with its options."""
    parser = argparse.ArgumentParser(prog="aturb")
    sub = parser.add_subparsers(dest="command")
    add_eval_chain_parsers(sub)

    args = parser.parse_args(["eval-chains", "chains", "--repeat", "3"])

    assert args.command == "eval-chains"
    assert args.chains_dir == "chains"
    assert args.repeat == 3
    assert args.results_dir is None
    assert args.config is None


def test_one_run_prints_a_line_and_a_summary(tmp_path, capsys):
    """A set of two chains prints one line per run and a summary."""
    _chains_folder(tmp_path)
    factory = _Factory([ANSWER_1, ANSWER_2, ANSWER_1])

    code = run_eval_chains_command(_args(tmp_path), _cfg(), factory)

    out = capsys.readouterr().out
    assert code == 0
    assert "run 01 chain chain_a pass steps=2/2 score=1.000" in out
    assert "run 01 chain chain_b pass steps=1/1 score=1.000" in out
    assert "summary chains=2 passed=2 failed=0 errored=0" in out
    assert len(factory.client.requests) == 3


def test_a_failing_chain_exits_one(tmp_path, capsys):
    """A chain whose step drifts a parameter exits with one."""
    _chains_folder(tmp_path)
    factory = _Factory([ANSWER_1, DRIFTED_SOURCE, ANSWER_1])

    code = run_eval_chains_command(_args(tmp_path), _cfg(), factory)

    out = capsys.readouterr().out
    assert code == 1
    assert "run 01 chain chain_a fail steps=1/2" in out
    assert "first_fail=step_02" in out
    assert "failed=1" in out


def test_a_repeated_run_prints_the_spread(tmp_path, capsys):
    """A chain that is run three times prints the spread of its score."""
    root = tmp_path / "chains"
    root.mkdir(parents=True, exist_ok=True)
    _chain_folder(root, CHAIN_A, 1)
    factory = _Factory([ANSWER_1, WRONG_SOURCE, ANSWER_1])

    code = run_eval_chains_command(_args(tmp_path, repeat=3), _cfg(), factory)

    out = capsys.readouterr().out
    assert code == 1
    assert "run 01 chain chain_a pass steps=1/1 score=1.000" in out
    assert "run 02 chain chain_a fail steps=0/1 score=0.889" in out
    assert "run 03 chain chain_a pass steps=1/1 score=1.000" in out
    assert "spread chain_a min=0.889 median=1.000 max=1.000" in out
    for index in (1, 2, 3):
        assert (tmp_path / "results" / f"run_{index:02d}" / CHAIN_A
                / "chain_result.toml").is_file()


@pytest.mark.parametrize("case", [
    "repeat", "missing", "empty", "broken", "expectation"])
def test_a_broken_input_exits_two(tmp_path, capsys, case):
    """A broken input stops the command before the first model call."""
    _prepare(tmp_path, case)
    factory = _Factory([ANSWER_1])
    repeat = 0 if case == "repeat" else 1

    code = run_eval_chains_command(_args(tmp_path, repeat=repeat), _cfg(),
                                   factory)

    assert code == 2
    assert factory.calls == 0
    assert "error:" in capsys.readouterr().err


def test_the_module_is_lazy():
    """Importing the client pulls in no heavy dependency."""
    result = subprocess.run(
        [sys.executable, "-c", LAZY_CHECK],
        capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "lazy check forbidden: []" in result.stdout


def test_the_summary_reports_the_output_watch(tmp_path, capsys):
    """The summary counts the steps near the output cap and the largest source."""
    _chains_folder(tmp_path)
    factory = _Factory([ANSWER_1, ANSWER_2, ANSWER_1])
    cfg = _cfg()
    cfg["agent"]["max_output_tokens"] = 50

    code = run_eval_chains_command(_args(tmp_path), cfg, factory)

    out = capsys.readouterr().out
    assert code == 0
    assert "output_ratio_warn=3" in out
    assert "max_source_lines=5" in out


def test_the_summary_reports_no_warning_by_default(tmp_path, capsys):
    """A run whose answers are small reports no output warning."""
    _chains_folder(tmp_path)
    factory = _Factory([ANSWER_1, ANSWER_2, ANSWER_1])

    code = run_eval_chains_command(_args(tmp_path), _cfg(), factory)

    out = capsys.readouterr().out
    assert code == 0
    assert "output_ratio_warn=0" in out
    assert "max_source_lines=5" in out
