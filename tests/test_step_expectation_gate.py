"""Tests for fail_on_expectation gating and revision rollback (P24-06)."""

from __future__ import annotations

from pathlib import Path

from aturb.agent.config import agent_settings
from aturb.agent.construct import construct_part
from aturb.agent.construct_plan import ConstructionPlan, ConstructionStep, StepExpectation
from aturb.agent.revisions import MANIFEST_FILE_NAME, load_history, read_manifest, read_part_source
from aturb.agent.step_checks import StepSnapshot
from aturb.agent.trace import read_trace
from aturb.agent.types import ModelRequest, ModelResponse
from aturb.packs import load_manifest
from aturb.verify.engineering import EngineeringReport
from packs.stub.runner import StubRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
STUB_PACK = load_manifest(REPO_ROOT / "packs" / "stub" / "pack.toml")
STEP1_SRC = ("# Units: millimetres\n# --- PARAMS ---\n"
             "LENGTH_MM = 120.0\nWIDTH_MM = 60.0\n# --- END PARAMS ---\n")
STEP2_SRC = ("# Units: millimetres\n# --- PARAMS ---\n"
             "LENGTH_MM = 130.0\nWIDTH_MM = 60.0\n# --- END PARAMS ---\n")


class _SeqClient:
    def __init__(self, answers: list[str]) -> None:
        self._answers = answers
        self._index = 0

    def complete(self, request: ModelRequest) -> ModelResponse:
        text = self._answers[min(self._index, len(self._answers) - 1)]
        self._index += 1
        return ModelResponse(text=text, input_tokens=80, output_tokens=40)


def _eng(bbox_x: float = 100.0, hole_count: int = 0) -> EngineeringReport:
    return EngineeringReport(
        bbox_min=(0.0, 0.0, 0.0),
        bbox_max=(bbox_x, 50.0, 10.0),
        bbox_size=(bbox_x, 50.0, 10.0),
        volume=50000.0,
        surface_area=13000.0,
        center_of_mass=(50.0, 25.0, 5.0),
        hole_count=hole_count,
        min_hole_spacing_mm=None,
        min_edge_margin_mm=None,
        dfm_findings=(),
    )


def _fake_snapshot(generated) -> StepSnapshot:
    src = ""
    if generated is not None and generated.part_path and generated.part_path.is_file():
        src = generated.part_path.read_text(encoding="utf-8")
    holes = 1 if "130.0" in src else 0
    return StepSnapshot(engineering=_eng(100.0, holes), single_solid=True)


def _two_step_plan() -> ConstructionPlan:
    return ConstructionPlan(
        part_id="part0001",
        summary="Plate then holes",
        steps=(
            ConstructionStep(
                step_id="step_01", title="Base", instruction="Build base",
                expect=(StepExpectation("bbox_x", "=", 100.0),),
            ),
            ConstructionStep(
                step_id="step_02", title="Holes", instruction="Add 4 holes",
                expect=(StepExpectation("hole_count", "+", 4.0),),
            ),
        ),
    )


def _runner() -> StubRunner:
    return StubRunner(settings={}, pack_dir=STUB_PACK.pack_dir)


def _settings() -> dict:
    return agent_settings({"agent": {"model": "fake-model"}})


def test_default_warn_only_completes_both_steps(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "aturb.agent.construct.snapshot_from_generate", _fake_snapshot)
    ws = tmp_path / "ws_warn"
    result = construct_part(
        "Build plate", "part0001", ws, _SeqClient([STEP1_SRC, STEP2_SRC]),
        _runner(), _settings(), STUB_PACK,
        plan=_two_step_plan(), render_views=False,
    )
    assert result.passed is True
    assert result.steps_completed == 2
    assert result.active_revision == "r0002"
    assert result.steps[1].step_checks[0]["passed"] is False
    step_checks = [
        e for e in read_trace(ws / "trace.jsonl")["events"]
        if e["kind"] == "step_check" and e["phase"] == "construct"
    ]
    assert step_checks[1]["status"] == "warn"


def test_fail_on_expectation_rolls_back_step_two(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "aturb.agent.construct.snapshot_from_generate", _fake_snapshot)
    ws = tmp_path / "ws_fail2"
    result = construct_part(
        "Build plate", "part0001", ws, _SeqClient([STEP1_SRC, STEP2_SRC]),
        _runner(), _settings(), STUB_PACK,
        plan=_two_step_plan(), render_views=False, fail_on_expectation=True,
    )
    assert result.passed is False
    assert result.status == "error"
    assert result.stop_reason == "expectation_failed"
    assert result.failed_step == "step_02"
    assert result.steps_completed == 1
    assert result.active_revision == "r0001"
    assert load_history(ws).active_revision == "r0001"
    synced_source = read_part_source(
        ws, read_manifest(ws / MANIFEST_FILE_NAME))
    assert "120.0" in synced_source
    assert "130.0" not in synced_source
    step_checks = [
        e for e in read_trace(ws / "trace.jsonl")["events"]
        if e["kind"] == "step_check" and e["phase"] == "construct"
    ]
    assert step_checks[1]["status"] == "error"


def test_fail_on_expectation_stops_step_one(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "aturb.agent.construct.snapshot_from_generate", _fake_snapshot)
    plan = ConstructionPlan(
        part_id="part0001",
        summary="Plate",
        steps=(ConstructionStep(
            step_id="step_01", title="Base", instruction="Build base",
            expect=(StepExpectation("bbox_x", "=", 200.0),),
        ),),
    )
    ws = tmp_path / "ws_fail1"
    result = construct_part(
        "Build plate", "part0001", ws, _SeqClient([STEP1_SRC]),
        _runner(), _settings(), STUB_PACK,
        plan=plan, render_views=False, fail_on_expectation=True,
    )
    assert result.passed is False
    assert result.stop_reason == "expectation_failed"
    assert result.failed_step == "step_01"
    assert result.steps_completed == 0
    assert result.steps[0].stop_reason == "expectation_failed"
