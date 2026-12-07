"""Tests for the runner of one edit task of an evaluation set.

The offline suite uses the stub pack and a canned client, so it never calls a
model and never needs a design system.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from aturb.agent.config import agent_settings
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.evals.edit_expect import format_expected_edit_toml
from aturb.evals.edit_runner import run_edit_task
from aturb.evals.edit_task import load_edit_task
from aturb.packs import load_manifest
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
TASK_ID = "plate_edit"
PART_ID = "plt0001"

SEED_SOURCE = (
    "# Units: millimetres\n# --- PARAMS ---\nLENGTH_MM = 120.0\n"
    "WIDTH_MM = 60.0\n# --- END PARAMS ---\n")
EDITED_SOURCE = (
    "# Units: millimetres\n# --- PARAMS ---\nLENGTH_MM = 130.0\n"
    "WIDTH_MM = 60.0\n# --- END PARAMS ---\n")
WRONG_SOURCE = (
    "# Units: millimetres\n# --- PARAMS ---\nLENGTH_MM = 140.0\n"
    "WIDTH_MM = 60.0\n# --- END PARAMS ---\n")
BROKEN_SOURCE = "# STUB: fail=syntax_error\n"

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


def _runner() -> StubRunner:
    """Return the runner of the stub pack."""
    return StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir)


def _settings() -> dict:
    """Return the agent settings of the tests."""
    settings = agent_settings({"agent": {"model": "fake-model"}})
    settings["max_attempts"] = 1
    return settings


def _task(tmp_path: Path, seed_source: str = SEED_SOURCE) -> Path:
    """Write an edit task folder and return it."""
    folder = tmp_path / TASK_ID
    (folder / "seed").mkdir(parents=True, exist_ok=True)
    (folder / "seed" / "plt0001_plate.stub").write_text(
        seed_source, encoding="utf-8")
    (folder / "instruction.md").write_text(
        "Lengthen the plate to 130 mm.\n", encoding="utf-8")
    (folder / "edit_task.toml").write_text(TASK_FILE, encoding="utf-8")
    (folder / "expected_edit.toml").write_text(
        format_expected_edit_toml(
            PART_ID, MEASURED, {"LENGTH_MM": "130.0"}, ["WIDTH_MM"]),
        encoding="utf-8")
    return folder


def _run(tmp_path, answer: str = EDITED_SOURCE, seed_source: str = SEED_SOURCE):
    """Run one edit task and return the record of the run."""
    task = load_edit_task(_task(tmp_path, seed_source))
    return run_edit_task(task, tmp_path / "results", _FakeClient(answer),
                         _runner(), _settings(), STUB_PACK, timeout_s=60)


def test_a_passing_edit_is_recorded(tmp_path):
    """An edit that matches the expectations is a pass."""
    record = _run(tmp_path)

    assert record.status == "pass"
    assert record.passed is True
    assert record.score == 1.0
    assert record.max_score == 1.0
    assert record.promoted is True
    assert record.failed_checks == ()
    assert record.drifted_params == ()
    assert record.attempts >= 1
    assert record.input_tokens == 100
    assert record.output_tokens == 50
    assert record.error == ""
    assert record.result_file.is_file()
    assert record.workspace_dir.is_dir()


def test_the_record_file_holds_the_run(tmp_path):
    """The record file holds the fields of the run and no absolute path."""
    record = _run(tmp_path)

    with record.result_file.open("rb") as handle:
        raw = tomllib.load(handle)

    assert raw["task_id"] == TASK_ID
    assert raw["part_id"] == PART_ID
    assert raw["status"] == "pass"
    assert raw["passed"] is True
    assert raw["score"] == 1.0
    assert raw["workspace_dir"] == "workspace"
    assert raw["result_file"] == "eval_result.toml"
    assert str(tmp_path) not in record.result_file.read_text(encoding="utf-8")


def test_the_change_report_is_recorded(tmp_path):
    """The record holds the text of the change report of the edit."""
    record = _run(tmp_path)

    assert "Changed parameters:" in record.change_report_text
    assert "LENGTH_MM" in record.change_report_text


def test_a_wrong_edit_fails_its_check(tmp_path):
    """An edit that changed the wrong value is a fail."""
    record = _run(tmp_path, answer=WRONG_SOURCE)

    assert record.status == "fail"
    assert record.passed is False
    assert record.score < 1.0
    assert record.promoted is True
    assert record.failed_checks == ("changed_params",)


def test_a_failing_build_is_an_error(tmp_path):
    """An edit whose build fails is an error and is never graded."""
    record = _run(tmp_path, answer=BROKEN_SOURCE)

    assert record.status == "error"
    assert record.passed is False
    assert record.promoted is False
    assert record.failed_checks == ("edit_not_promoted",)
    assert record.error


def test_a_failing_seed_is_an_error(tmp_path):
    """A task whose starting part does not build is an error."""
    record = _run(tmp_path, seed_source=BROKEN_SOURCE)

    assert record.status == "error"
    assert record.passed is False
    assert record.promoted is False
    assert record.stop_reason == "seed_failed"
    assert record.error
    assert record.failed_checks == ()


def test_the_workspace_of_a_run_is_fresh(tmp_path):
    """A stale workspace of an earlier run is removed before the run."""
    task = load_edit_task(_task(tmp_path))
    results = tmp_path / "results"
    stale = results / TASK_ID / "workspace"
    stale.mkdir(parents=True)
    (stale / "leftover.txt").write_text("old", encoding="utf-8")

    record = run_edit_task(task, results, _FakeClient(), _runner(), _settings(),
                           STUB_PACK, timeout_s=60)

    assert record.status == "pass"
    assert not (stale / "leftover.txt").exists()


class _SequenceClient:
    """A model client that answers with one canned candidate per call."""

    def __init__(self, answers: list[str]):
        self.answers = list(answers)
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(
            text=self.answers[index], input_tokens=100, output_tokens=50)


def test_the_record_holds_the_output_ratio_and_the_source_lines(tmp_path):
    """The record and its file hold the output ratio and the source line count."""
    record = _run(tmp_path)

    assert record.output_tokens_ratio == 50 / 8000
    assert record.source_lines == 5
    with record.result_file.open("rb") as handle:
        raw = tomllib.load(handle)
    assert raw["output_tokens_ratio"] == 50 / 8000
    assert raw["source_lines"] == 5


def test_the_output_ratio_is_zero_when_the_cap_is_zero(tmp_path):
    """A zero output cap gives a zero ratio and never divides by zero."""
    task = load_edit_task(_task(tmp_path))
    settings = _settings()
    settings["max_output_tokens"] = 0

    record = run_edit_task(task, tmp_path / "results", _FakeClient(),
                           _runner(), settings, STUB_PACK, timeout_s=60)

    assert record.output_tokens_ratio == 0.0
    assert record.source_lines == 5


def test_the_output_ratio_uses_the_final_attempt_only(tmp_path):
    """The ratio watches the last attempt, not the cumulative token count."""
    task = load_edit_task(_task(tmp_path))
    settings = _settings()
    settings["max_attempts"] = 2
    client = _SequenceClient([BROKEN_SOURCE, EDITED_SOURCE])

    record = run_edit_task(task, tmp_path / "results", client, _runner(),
                           settings, STUB_PACK, timeout_s=60)

    assert record.status == "pass"
    assert record.attempts == 2
    assert record.output_tokens == 100
    assert record.output_tokens_ratio == 50 / 8000


def test_a_failing_seed_has_no_source_lines(tmp_path):
    """A task that never seeded a part has no source to count."""
    record = _run(tmp_path, seed_source=BROKEN_SOURCE)

    assert record.source_lines == 0
    assert record.output_tokens_ratio == 0.0
