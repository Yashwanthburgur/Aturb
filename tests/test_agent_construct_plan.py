"""Offline tests for the incremental construction plan schema and planner."""

import json
from pathlib import Path

import pytest

from aturb.agent.construct_plan import (
    build_plan_prompt,
    load_plan,
    parse_plan_response,
    plan_construction,
    save_plan,
)
from aturb.agent.types import ModelResponse

PLAN_JSON = json.dumps({
    "summary": "base then details",
    "steps": [
        {"title": "base", "instruction": "build the base", "verify_focus": "solid"},
        {"title": "holes", "instruction": "add holes", "verify_focus": "holes"},
        {"title": "finish", "instruction": "finish edges", "verify_focus": "edges"},
    ],
})
FENCED = f"```json\n{PLAN_JSON}\n```"


class _Client:
    def __init__(self, answer):
        self.answer = answer
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return ModelResponse(text=self.answer, input_tokens=100, output_tokens=50)


def _settings():
    return {"model": "fake", "max_output_tokens": 8000,
            "input_price_per_mtok": 0.0, "output_price_per_mtok": 0.0}


def test_build_plan_prompt_requires_self_contained_steps():
    prompt = build_plan_prompt("build a plate", "part0001")
    lowered = " ".join(prompt.lower().split())
    assert "self-contained" in lowered
    assert "every exact numeric dimension" in lowered
    assert "never mention deferred features" in lowered
    assert "step_01 describes only the base solid" in lowered
    assert "atomic steps" in lowered


def test_parse_fenced_and_raw_json():
    for text in (FENCED, PLAN_JSON):
        plan = parse_plan_response(text, "part0001")
        assert plan.part_id == "part0001"
        assert [step.step_id for step in plan.steps] == [
            "step_01", "step_02", "step_03"]
        assert plan.steps[0].verify_focus == "solid"


def test_parse_rejects_invalid_json():
    with pytest.raises(ValueError, match="JSON"):
        parse_plan_response("not a plan", "part0001")


def test_parse_rejects_empty_steps():
    with pytest.raises(ValueError, match="non-empty steps"):
        parse_plan_response('{"summary":"x","steps":[]}', "part0001")


def test_parse_rejects_too_many_steps():
    with pytest.raises(ValueError, match="steps"):
        parse_plan_response(PLAN_JSON, "part0001", max_steps=2)


def test_parse_rejects_missing_title_or_instruction():
    for key in ("title", "instruction"):
        data = json.loads(PLAN_JSON)
        del data["steps"][0][key]
        with pytest.raises(ValueError, match="title and instruction"):
            parse_plan_response(json.dumps(data), "part0001")


def test_plan_construction_happy_path():
    client = _Client(FENCED)
    result = plan_construction(
        "build a plate", "part0001", client, _settings())
    assert result.ok and result.stop_reason == "planned"
    assert result.plan is not None and len(result.plan.steps) == 3
    assert result.input_tokens == 100 and result.output_tokens == 50
    assert len(client.requests) == 1


def test_plan_construction_question():
    result = plan_construction("build", "part0001", _Client("ASK: which size?"),
                               _settings())
    assert not result.ok and result.stop_reason == "question"
    assert result.error == "which size?"


def test_plan_construction_model_error():
    result = plan_construction("build", "part0001", _Client(RuntimeError("down")),
                               _settings())
    assert not result.ok and result.stop_reason == "model_error"
    assert "down" in result.error


def test_plan_construction_parse_error():
    result = plan_construction(
        "build", "part0001", _Client("not json"), _settings())
    assert not result.ok and result.stop_reason == "parse_error"


def test_save_and_load_round_trip_uses_lf(tmp_path: Path):
    plan = parse_plan_response(PLAN_JSON, "part0001")
    path = save_plan(plan, tmp_path / "plan.toml")
    assert b"\r" not in path.read_bytes()
    assert load_plan(path) == plan


def test_load_rejects_invalid_toml(tmp_path: Path):
    path = tmp_path / "bad.toml"
    path.write_text("not = [valid", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid"):
        load_plan(path)


def test_build_plan_prompt_preserves_manufacturing_context():
    prompt = build_plan_prompt("build a bent sheet-metal bracket", "part0001")
    lowered = " ".join(prompt.lower().split())
    assert "manufacturing process" in lowered
    assert "sheet" in lowered
    assert "step_01" in lowered
    assert "self-contained" in lowered
    assert "bend-compatible" in lowered
    for banned in ("freecad", "sheetmetalcmd", "partdesign", "workbench"):
        assert banned not in lowered
