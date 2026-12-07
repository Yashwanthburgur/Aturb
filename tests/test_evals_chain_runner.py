"""Tests for the runner of one multi-step edit chain of an evaluation set.

The offline suite uses the stub pack and a canned client, so it never calls a
model and never needs a design system.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from aturb.agent.config import agent_settings
from aturb.agent.revisions import load_history
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.evals.chain_runner import run_chain_task
from aturb.evals.chain_task import load_chain_task
from aturb.evals.edit_expect import format_expected_edit_toml
from aturb.evals.edit_task import EditTaskError
from aturb.packs import load_manifest
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
CHAIN_ID = "plate_chain"
PART_ID = "plt0001"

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
ANSWER_3 = _source(140.0, 70.0)
DRIFTED_SOURCE = _source(120.0, 70.0)
BROKEN_SOURCE = "# STUB: fail=syntax_error\n"

STEP_SPECS = (
    ({"LENGTH_MM": "130.0"}, ["WIDTH_MM"]),
    ({"WIDTH_MM": "70.0"}, ["LENGTH_MM"]),
    ({"LENGTH_MM": "140.0"}, ["WIDTH_MM"]),
)
ORACLES = (ANSWER_1, ANSWER_2, ANSWER_3)

CHAIN_FILE = (
    f'chain_id = "{CHAIN_ID}"\npart_id = "{PART_ID}"\n'
    'name = "Three edits of one plate"\n'
    'description = "Three ordered edits of the same plate."\n'
    'seed_part = "seed/plt0001_plate.stub"\n'
    'steps = ["step_01", "step_02", "step_03"]\n')


class _FakeClient:
    """A model client that answers with one canned candidate per call."""

    def __init__(self, answers: list[str]):
        self.answers = list(answers)
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.answers) - 1)
        return ModelResponse(
            text=self.answers[index], input_tokens=100, output_tokens=50)


def _runner() -> StubRunner:
    """Return the runner of the stub pack."""
    return StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir)


def _settings() -> dict:
    """Return the agent settings of the tests."""
    settings = agent_settings({"agent": {"model": "fake-model"}})
    settings["max_attempts"] = 1
    return settings


def _chain_folder(tmp_path: Path, seed_source: str = SEED_SOURCE) -> Path:
    """Write a chain folder with three steps and return it."""
    folder = tmp_path / "chains" / CHAIN_ID
    (folder / "seed").mkdir(parents=True, exist_ok=True)
    (folder / "seed" / "plt0001_plate.stub").write_text(
        seed_source, encoding="utf-8")
    for index, (changed, unchanged) in enumerate(STEP_SPECS, start=1):
        step_id = f"step_{index:02d}"
        step_dir = folder / step_id
        (step_dir / "oracle").mkdir(parents=True, exist_ok=True)
        (step_dir / "instruction.md").write_text(
            f"Make the edit of step {index}.\n", encoding="utf-8")
        (step_dir / "oracle" / "plt0001_plate.stub").write_text(
            ORACLES[index - 1], encoding="utf-8")
        (step_dir / "expected_edit.toml").write_text(
            format_expected_edit_toml(PART_ID, MEASURED, changed, unchanged),
            encoding="utf-8")
    (folder / "chain.toml").write_text(CHAIN_FILE, encoding="utf-8")
    return folder


def _run(tmp_path, answers, *, stop_on_fail=True, seed_source=SEED_SOURCE):
    """Run one chain and return the record of the run and the client."""
    chain = load_chain_task(_chain_folder(tmp_path, seed_source))
    client = _FakeClient(answers)
    record = run_chain_task(chain, tmp_path / "results", client, _runner(),
                            _settings(), STUB_PACK, timeout_s=60,
                            stop_on_fail=stop_on_fail)
    return record, client


def test_a_passing_chain_is_recorded(tmp_path):
    """A chain whose every step matches its expectations is a pass."""
    record, client = _run(tmp_path, [ANSWER_1, ANSWER_2, ANSWER_3])

    assert record.status == "pass"
    assert record.passed is True
    assert record.score == 1.0
    assert record.max_score == 1.0
    assert record.steps_passed == 3
    assert record.total_steps == 3
    assert record.first_failed_step == ""
    assert record.stop_reason == "completed"
    assert record.error == ""
    assert [step.step_id for step in record.steps] == [
        "step_01", "step_02", "step_03"]
    assert all(step.passed for step in record.steps)
    assert record.attempts == 3
    assert record.input_tokens == 300
    assert record.output_tokens == 150
    assert len(client.requests) == 3


def test_the_chain_runs_on_one_workspace(tmp_path):
    """Every step of the chain edits the same workspace, one revision at a time."""
    record, _ = _run(tmp_path, [ANSWER_1, ANSWER_2, ANSWER_3])

    history = load_history(record.workspace_dir)
    assert [entry.id for entry in history.revisions] == [
        "r0001", "r0002", "r0003", "r0004"]
    assert all(entry.status == "ok" for entry in history.revisions)


def test_the_result_file_holds_the_run(tmp_path):
    """The result file holds the fields of the run and no absolute path."""
    record, _ = _run(tmp_path, [ANSWER_1, ANSWER_2, ANSWER_3])

    with record.result_file.open("rb") as handle:
        raw = tomllib.load(handle)

    assert raw["chain_id"] == CHAIN_ID
    assert raw["part_id"] == PART_ID
    assert raw["status"] == "pass"
    assert raw["passed"] is True
    assert raw["score"] == 1.0
    assert raw["steps_passed"] == 3
    assert raw["total_steps"] == 3
    assert raw["first_failed_step"] == ""
    assert raw["stop_reason"] == "completed"
    assert raw["workspace_dir"] == "workspace"
    assert raw["result_file"] == "chain_result.toml"
    assert [step["step_id"] for step in raw["steps"]] == [
        "step_01", "step_02", "step_03"]
    assert str(tmp_path) not in record.result_file.read_text(encoding="utf-8")


def test_a_drifted_parameter_stops_the_chain(tmp_path):
    """A step that drifts a parameter of the step before it stops the chain."""
    record, client = _run(tmp_path, [ANSWER_1, DRIFTED_SOURCE, ANSWER_3])

    assert len(client.requests) == 2
    assert record.status == "fail"
    assert record.passed is False
    assert record.steps_passed == 1
    assert record.total_steps == 3
    assert record.first_failed_step == "step_02"
    assert record.stop_reason == "step_failed"
    assert record.steps[1].drifted_params == ("LENGTH_MM",)
    assert record.steps[1].failed_checks == ("unchanged_params",)
    assert record.score == (1.0 + record.steps[1].score) / 3


def test_a_failed_build_stops_the_chain(tmp_path):
    """A step that was not promoted stops the chain, even without stop_on_fail."""
    record, client = _run(tmp_path, [ANSWER_1, BROKEN_SOURCE, ANSWER_3],
                          stop_on_fail=False)

    assert len(client.requests) == 2
    assert record.status == "error"
    assert record.passed is False
    assert record.steps_passed == 1
    assert record.first_failed_step == "step_02"
    assert record.steps[1].promoted is False
    assert record.steps[1].failed_checks == ("edit_not_promoted",)
    assert record.stop_reason == record.steps[1].stop_reason
    assert record.stop_reason not in ("", "completed", "step_failed")


def test_a_failing_seed_is_an_error(tmp_path):
    """A chain whose starting part does not build is an error."""
    record, client = _run(tmp_path, [ANSWER_1], seed_source=BROKEN_SOURCE)

    assert record.status == "error"
    assert record.passed is False
    assert record.steps_passed == 0
    assert record.total_steps == 3
    assert record.first_failed_step == ""
    assert record.stop_reason == "build_failed"
    assert record.steps == ()
    assert client.requests == []
    assert record.result_file.is_file()


def test_a_missing_expectation_file_is_refused(tmp_path):
    """A chain with a missing expectation file never calls the model."""
    folder = _chain_folder(tmp_path)
    (folder / "step_02" / "expected_edit.toml").unlink()
    chain = load_chain_task(folder)
    client = _FakeClient([ANSWER_1])

    with pytest.raises(EditTaskError):
        run_chain_task(chain, tmp_path / "results", client, _runner(),
                       _settings(), STUB_PACK, timeout_s=60)

    assert client.requests == []


def test_the_step_records_hold_the_output_ratio_and_the_source_lines(tmp_path):
    """Every step record and its file hold the output ratio and the line count."""
    record, _ = _run(tmp_path, [ANSWER_1, ANSWER_2, ANSWER_3])

    for step in record.steps:
        assert step.output_tokens_ratio == 50 / 8000
        assert step.source_lines == 5
    with record.result_file.open("rb") as handle:
        raw = tomllib.load(handle)
    for step in raw["steps"]:
        assert step["output_tokens_ratio"] == 50 / 8000
        assert step["source_lines"] == 5


def test_the_output_ratio_is_zero_when_the_cap_is_zero(tmp_path):
    """A zero output cap gives a zero ratio and never divides by zero."""
    chain = load_chain_task(_chain_folder(tmp_path))
    settings = _settings()
    settings["max_output_tokens"] = 0

    record = run_chain_task(
        chain, tmp_path /
        "results", _FakeClient([ANSWER_1, ANSWER_2, ANSWER_3]),
        _runner(), settings, STUB_PACK, timeout_s=60)

    assert all(step.output_tokens_ratio == 0.0 for step in record.steps)
    assert all(step.source_lines == 5 for step in record.steps)


def test_the_output_ratio_uses_the_final_attempt_only(tmp_path):
    """The ratio watches the last attempt, not the cumulative token count."""
    chain = load_chain_task(_chain_folder(tmp_path))
    settings = _settings()
    settings["max_attempts"] = 2
    client = _FakeClient([BROKEN_SOURCE, ANSWER_1, ANSWER_2, ANSWER_3])

    record = run_chain_task(chain, tmp_path / "results", client, _runner(),
                            settings, STUB_PACK, timeout_s=60)

    first = record.steps[0]
    assert first.attempts == 2
    assert first.output_tokens == 100
    assert first.output_tokens_ratio == 50 / 8000
    assert record.steps[1].output_tokens_ratio == 50 / 8000


def _round_trip_chain_folder(tmp_path: Path) -> Path:
    """Write a chain whose second step reverts to the seed and return it."""
    folder = tmp_path / "chains" / CHAIN_ID
    (folder / "seed").mkdir(parents=True, exist_ok=True)
    (folder / "seed" / "plt0001_plate.stub").write_text(
        SEED_SOURCE, encoding="utf-8")
    step_dir = folder / "step_01"
    (step_dir / "oracle").mkdir(parents=True, exist_ok=True)
    (step_dir / "instruction.md").write_text(
        "Lengthen the plate.\n", encoding="utf-8")
    (step_dir / "oracle" / "plt0001_plate.stub").write_text(
        ANSWER_1, encoding="utf-8")
    (step_dir / "expected_edit.toml").write_text(
        format_expected_edit_toml(
            PART_ID, MEASURED, {"LENGTH_MM": "130.0"}, ["WIDTH_MM"]),
        encoding="utf-8")
    step_dir = folder / "step_02"
    step_dir.mkdir(parents=True, exist_ok=True)
    (step_dir / "instruction.md").write_text(
        "Revert to the seed.\n", encoding="utf-8")
    (step_dir / "expected_edit.toml").write_text(
        format_expected_edit_toml(
            PART_ID, MEASURED, {"LENGTH_MM": "120.0"}, ["WIDTH_MM"]),
        encoding="utf-8")
    (folder / "chain.toml").write_text(
        CHAIN_FILE.replace(
            'steps = ["step_01", "step_02", "step_03"]',
            'steps = ["step_01", {step = "step_02", expect_like = "seed"}]'),
        encoding="utf-8")
    return folder


def test_an_expect_like_step_passes_when_the_part_returns(tmp_path):
    """A round trip passes when the model returns to the earlier state."""
    chain = load_chain_task(_round_trip_chain_folder(tmp_path))
    client = _FakeClient([ANSWER_1, SEED_SOURCE])

    record = run_chain_task(chain, tmp_path / "results", client, _runner(),
                            _settings(), STUB_PACK, timeout_s=60)

    assert record.status == "pass"
    assert record.total_steps == 2
    assert record.steps_passed == 2
    assert record.steps[1].passed is True


def test_an_expect_like_step_fails_when_the_part_drifts(tmp_path):
    """A round trip fails when the model does not return to the earlier state."""
    chain = load_chain_task(_round_trip_chain_folder(tmp_path))
    client = _FakeClient([ANSWER_1, ANSWER_2])

    record = run_chain_task(chain, tmp_path / "results", client, _runner(),
                            _settings(), STUB_PACK, timeout_s=60)

    assert record.status == "fail"
    assert record.steps_passed == 1
    assert record.first_failed_step == "step_02"
    assert record.steps[1].passed is False
    assert "changed_params" in record.steps[1].failed_checks
