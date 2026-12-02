"""Tests for the command-line client of the evaluation of edit tasks.

The suite uses the stub pack and a canned client, so it never calls a model.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from aturb.agent.types import ModelRequest, ModelResponse
from aturb.evals.edit_cli import add_eval_edit_parsers, run_eval_edits_command
from aturb.evals.edit_expect import format_expected_edit_toml

TASK_ID = "plate_edit"
PART_ID = "plt0001"

LAZY_CHECK = (
    "import sys, aturb.evals.edit_cli; "
    "bad=[m for m in ('build123d','OCP','numpy','scipy','sklearn',"
    "'aturb.verify','aturb.evals.edit_runner','aturb.agent.edit',"
    "'aturb.agent.seed') if m in sys.modules]; "
    "print('lazy check forbidden:', bad); assert not bad")

SEED_SOURCE = (
    "# Units: millimetres\n# --- PARAMS ---\nLENGTH_MM = 120.0\n"
    "WIDTH_MM = 60.0\n# --- END PARAMS ---\n")
EDITED_SOURCE = (
    "# Units: millimetres\n# --- PARAMS ---\nLENGTH_MM = 130.0\n"
    "WIDTH_MM = 60.0\n# --- END PARAMS ---\n")
WRONG_SOURCE = (
    "# Units: millimetres\n# --- PARAMS ---\nLENGTH_MM = 140.0\n"
    "WIDTH_MM = 60.0\n# --- END PARAMS ---\n")

MEASURED = {
    "volume_mm3": 35214.601837, "bbox_size_mm": [120.0, 60.0, 5.0],
    "hole_count": 2, "hole_diameters_mm": [10.0, 10.0],
    "face_types": {"cylinder": 2, "plane": 6},
}

TASK_FILE = (
    'task_id = "plate_edit"\npart_id = "plt0001"\n'
    'name = "Lengthen the plate"\n'
    'description = "Lengthen the plate from 120 mm to 130 mm."\n'
    'seed_part = "seed/plt0001_plate.stub"\n'
    'instruction_file = "instruction.md"\n')


class _FakeClient:
    """A model client that answers with one canned candidate."""

    def __init__(self, answer: str = EDITED_SOURCE):
        self.answer = answer
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        return ModelResponse(
            text=self.answer, input_tokens=100, output_tokens=50)


class _Factory:
    """A model client factory that hands out one canned client."""

    def __init__(self, answer: str = EDITED_SOURCE):
        self.client = _FakeClient(answer)
        self.calls = 0

    def __call__(self, settings: dict) -> _FakeClient:
        self.calls += 1
        return self.client


def _task_folder(tmp_path: Path, expectation: str = "good") -> Path:
    """Write one edit task folder and return it."""
    folder = tmp_path / "edits" / TASK_ID
    (folder / "seed").mkdir(parents=True, exist_ok=True)
    (folder / "seed" / "plt0001_plate.stub").write_text(
        SEED_SOURCE, encoding="utf-8")
    (folder / "instruction.md").write_text(
        "Lengthen the plate to 130 mm.\n", encoding="utf-8")
    (folder / "edit_task.toml").write_text(TASK_FILE, encoding="utf-8")
    if expectation == "good":
        text = format_expected_edit_toml(
            PART_ID, MEASURED, {"LENGTH_MM": "130.0"}, ["WIDTH_MM"])
    elif expectation == "missing":
        text = None
    else:
        text = expectation
    if text is not None:
        (folder / "expected_edit.toml").write_text(text, encoding="utf-8")
    return folder


def _args(tmp_path: Path, repeat: int = 1) -> argparse.Namespace:
    """Return the arguments of the eval-edits command."""
    return argparse.Namespace(
        edits_dir=str(tmp_path / "edits"),
        results_dir=str(tmp_path / "results"),
        repeat=repeat)


def _cfg() -> dict:
    """Return the configuration of the tests."""
    return {
        "active_pack": "stub",
        "timeouts": {"build_s": 60},
        "agent": {"model": "fake-model", "max_attempts": 1},
    }


def test_the_parser_is_registered():
    """The eval-edits subcommand is registered with its options."""
    parser = argparse.ArgumentParser(prog="aturb")
    sub = parser.add_subparsers(dest="command")
    add_eval_edit_parsers(sub)

    args = parser.parse_args(["eval-edits", "edits", "--repeat", "3"])

    assert args.command == "eval-edits"
    assert args.edits_dir == "edits"
    assert args.repeat == 3
    assert args.results_dir is None
    assert args.config is None


def test_one_run_prints_a_line_and_a_summary(tmp_path, capsys):
    """A set of one task prints one line per run and a summary."""
    _task_folder(tmp_path)
    factory = _Factory()

    code = run_eval_edits_command(_args(tmp_path), _cfg(), factory)

    out = capsys.readouterr().out
    assert code == 0
    assert "run 01 task plate_edit pass score=1.0" in out
    assert "summary tasks=1 passed=1 failed=0 errored=0 score=1.0" in out
    assert len(factory.client.requests) == 1


def test_the_results_are_written_to_the_results_folder(tmp_path):
    """The record of the run is written under the results folder."""
    _task_folder(tmp_path)

    run_eval_edits_command(_args(tmp_path), _cfg(), _Factory())

    assert (tmp_path / "results" / TASK_ID / "eval_result.toml").is_file()


def test_a_repeated_run_prints_the_spread(tmp_path, capsys):
    """A set that is run twice prints the spread of the score."""
    _task_folder(tmp_path)

    code = run_eval_edits_command(
        _args(tmp_path, repeat=2), _cfg(), _Factory())

    out = capsys.readouterr().out
    assert code == 0
    assert "run 01 task plate_edit pass score=1.0" in out
    assert "run 02 task plate_edit pass score=1.0" in out
    assert "spread plate_edit min=1.0 median=1.0 max=1.0" in out
    assert (tmp_path / "results" / "run_01" / TASK_ID
            / "eval_result.toml").is_file()
    assert (tmp_path / "results" / "run_02" / TASK_ID
            / "eval_result.toml").is_file()


def test_a_failing_task_exits_one(tmp_path, capsys):
    """A task whose edit does not match the expectations exits with one."""
    _task_folder(tmp_path)
    factory = _Factory(WRONG_SOURCE)

    code = run_eval_edits_command(_args(tmp_path), _cfg(), factory)

    out = capsys.readouterr().out
    assert code == 1
    assert "run 01 task plate_edit fail score=" in out
    assert "failed=1" in out


def test_a_broken_task_exits_two_without_calling_the_model(tmp_path, capsys):
    """A task whose file is broken stops the command before the first call."""
    folder = _task_folder(tmp_path)
    (folder / "edit_task.toml").write_text("task_id = = broken\n", encoding="utf-8")
    factory = _Factory()

    code = run_eval_edits_command(_args(tmp_path), _cfg(), factory)

    assert code == 2
    assert factory.client.requests == []
    assert "error:" in capsys.readouterr().err


def test_a_missing_expectation_file_exits_two_without_calling_the_model(
        tmp_path, capsys):
    """A task without an expectation file stops the command before the call."""
    _task_folder(tmp_path, expectation="missing")
    factory = _Factory()

    code = run_eval_edits_command(_args(tmp_path), _cfg(), factory)

    assert code == 2
    assert factory.client.requests == []
    assert "error:" in capsys.readouterr().err


def test_an_empty_set_exits_two(tmp_path, capsys):
    """A set without a task stops the command."""
    (tmp_path / "edits").mkdir(parents=True)
    factory = _Factory()

    code = run_eval_edits_command(_args(tmp_path), _cfg(), factory)

    assert code == 2
    assert factory.client.requests == []
    assert "error:" in capsys.readouterr().err


def test_the_module_is_lazy():
    """Importing the client pulls in no heavy dependency."""
    result = subprocess.run(
        [sys.executable, "-c", LAZY_CHECK],
        capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "lazy check forbidden: []" in result.stdout
