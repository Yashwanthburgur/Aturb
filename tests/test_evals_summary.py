"""End-to-end tests for portable edit and chain run summaries."""

from __future__ import annotations

import argparse
import tomllib
from pathlib import Path

from aturb.agent.types import ModelRequest, ModelResponse
from aturb.evals.chain_cli import run_eval_chains_command
from aturb.evals.edit_cli import run_eval_edits_command
from aturb.evals.edit_expect import format_expected_edit_toml

SEED = "# --- PARAMS ---\nLENGTH_MM = 120.0\nWIDTH_MM = 60.0\n# --- END PARAMS ---\n"
ANSWER = "# --- PARAMS ---\nLENGTH_MM = 130.0\nWIDTH_MM = 60.0\n# --- END PARAMS ---\n"
MEASURED = {
    "volume_mm3": 35214.601837, "bbox_size_mm": [120.0, 60.0, 5.0],
    "hole_count": 2, "hole_diameters_mm": [10.0, 10.0],
    "face_types": {"cylinder": 2, "plane": 6},
}


class _FakeClient:
    def complete(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(text=ANSWER, input_tokens=100, output_tokens=50)


class _Factory:
    def __init__(self):
        self.client = _FakeClient()
        self.calls = 0

    def __call__(self, settings: dict) -> _FakeClient:
        self.calls += 1
        return self.client


def _cfg() -> dict:
    return {"active_pack": "stub", "timeouts": {"build_s": 60},
            "agent": {"model": "fake-model", "max_attempts": 1}}


def _expectation() -> str:
    return format_expected_edit_toml(
        "plt0001", MEASURED, {"LENGTH_MM": "130.0"}, ["WIDTH_MM"])


def _edit_folder(root: Path) -> Path:
    folder = root / "edits" / "plate_edit"
    (folder / "seed").mkdir(parents=True, exist_ok=True)
    (folder / "seed" / "plt0001_plate.stub").write_text(SEED, encoding="utf-8")
    (folder / "instruction.md").write_text("Lengthen the plate.\n", encoding="utf-8")
    (folder / "expected_edit.toml").write_text(_expectation(), encoding="utf-8")
    (folder / "edit_task.toml").write_text(
        'task_id = "plate_edit"\npart_id = "plt0001"\nname = "Edit"\n'
        'description = "Edit"\nseed_part = "seed/plt0001_plate.stub"\n'
        'instruction_file = "instruction.md"\n', encoding="utf-8")
    return folder


def _chain_folder(root: Path) -> Path:
    folder = root / "chains" / "chain_a"
    (folder / "seed").mkdir(parents=True, exist_ok=True)
    (folder / "seed" / "plt0001_plate.stub").write_text(SEED, encoding="utf-8")
    step = folder / "step_01"
    step.mkdir(parents=True, exist_ok=True)
    (step / "instruction.md").write_text("Lengthen the plate.\n", encoding="utf-8")
    (step / "expected_edit.toml").write_text(_expectation(), encoding="utf-8")
    (folder / "chain.toml").write_text(
        'chain_id = "chain_a"\npart_id = "plt0001"\nname = "Chain"\n'
        'description = "Chain"\nseed_part = "seed/plt0001_plate.stub"\n'
        'steps = ["step_01"]\n', encoding="utf-8")
    return folder


def _load(path: Path) -> dict:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def test_repeated_edit_runs_write_portable_summary(tmp_path):
    _edit_folder(tmp_path)
    args = argparse.Namespace(
        edits_dir=str(tmp_path / "edits"),
        results_dir=str(tmp_path / "edit_results"), repeat=2)

    code = run_eval_edits_command(args, _cfg(), _Factory())

    path = tmp_path / "edit_results" / "summary.toml"
    raw = path.read_text(encoding="utf-8")
    data = _load(path)
    assert code == 0
    assert data["kind"] == "edits"
    assert data["repeats"] == 2
    assert data["tasks"] == 1
    assert data["total_runs"] == 2
    assert (data["passed"], data["failed"], data["errored"]) == (2, 0, 0)
    assert data["mean_score"] == 1.0
    assert data["input_tokens"] == 200
    assert data["output_tokens"] == 100
    assert data["spread"][0]["run_count"] == 2
    assert data["spread"][0]["pass_count"] == 2
    assert data["spread"][0]["min_score"] == 1.0
    assert data["spread"][0]["median_score"] == 1.0
    assert data["spread"][0]["max_score"] == 1.0
    assert [run["repeat"] for run in data["runs"]] == [1, 2]
    assert all(run["status"] == "pass" for run in data["runs"])
    assert str(tmp_path) not in raw


def test_repeated_chain_runs_write_portable_summary(tmp_path):
    _chain_folder(tmp_path)
    args = argparse.Namespace(
        chains_dir=str(tmp_path / "chains"),
        results_dir=str(tmp_path / "chain_results"), repeat=2)

    code = run_eval_chains_command(args, _cfg(), _Factory())

    path = tmp_path / "chain_results" / "summary.toml"
    raw = path.read_text(encoding="utf-8")
    data = _load(path)
    assert code == 0
    assert data["kind"] == "chains"
    assert data["repeats"] == 2
    assert data["chains"] == 1
    assert data["total_runs"] == 2
    assert data["mean_score"] == 1.0
    assert data["spread"][0]["min_score"] == 1.0
    assert data["spread"][0]["median_score"] == 1.0
    assert data["spread"][0]["max_score"] == 1.0
    assert [run["repeat"] for run in data["runs"]] == [1, 2]
    assert all(run["steps_passed"] == 1 for run in data["runs"])
    assert all(run["total_steps"] == 1 for run in data["runs"])
    assert all(run["first_failed_step"] == "" for run in data["runs"])
    assert str(tmp_path) not in raw


def test_failed_validation_writes_no_summary(tmp_path):
    (tmp_path / "edits").mkdir()
    edit_args = argparse.Namespace(
        edits_dir=str(tmp_path / "edits"),
        results_dir=str(tmp_path / "edit_results"), repeat=1)
    assert run_eval_edits_command(edit_args, _cfg(), _Factory()) == 2
    assert not (tmp_path / "edit_results" / "summary.toml").exists()

    (tmp_path / "chains").mkdir()
    chain_args = argparse.Namespace(
        chains_dir=str(tmp_path / "chains"),
        results_dir=str(tmp_path / "chain_results"), repeat=1)
    assert run_eval_chains_command(chain_args, _cfg(), _Factory()) == 2
    assert not (tmp_path / "chain_results" / "summary.toml").exists()
