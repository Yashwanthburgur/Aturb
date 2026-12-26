"""Tests for StepExpectation types and measurable key/op whitelists (P24-02)."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from aturb.agent.construct_plan import (
    MEASURABLE_KEYS,
    OPS,
    ConstructionStep,
    StepExpectation,
    is_measurable_key,
)
from aturb.agent.construct_types import StepExpectation as ReexportedStepExpectation


def test_step_expectation_defaults_and_immutability() -> None:
    exp = StepExpectation(key="hole_count", op="increase")
    assert exp.key == "hole_count"
    assert exp.op == "increase"
    assert exp.value is None
    assert ReexportedStepExpectation is StepExpectation
    with pytest.raises(FrozenInstanceError):
        exp.value = 4.0  # type: ignore[misc]


def test_construction_step_defaults_to_empty_expect_tuple() -> None:
    step = ConstructionStep(
        step_id="step_01", title="Base", instruction="Build base")
    assert step.expect == ()
    exp = StepExpectation(key="single_solid", op="=", value=1.0)
    step_with = ConstructionStep(
        step_id="step_01", title="Base", instruction="Build base", expect=(exp,),
    )
    assert step_with.expect == (exp,)


def test_measurable_keys_and_ops_whitelists() -> None:
    assert MEASURABLE_KEYS == (
        "hole_count", "bbox_x", "bbox_y", "bbox_z", "volume", "single_solid",
    )
    assert OPS == ("=", "+", "-", "increase", "decrease", "unchanged")
    for key in MEASURABLE_KEYS:
        assert is_measurable_key(key)
    assert is_measurable_key("faces_plane")
    assert is_measurable_key("faces_cylinder")
    assert not is_measurable_key("faces_")
    assert not is_measurable_key("unknown_metric")
    assert not is_measurable_key("")


def test_parse_plan_with_valid_and_invalid_expectations() -> None:
    from aturb.agent.construct_plan import build_plan_prompt, parse_plan_response

    prompt = build_plan_prompt("A 100x50x5 mm plate with 4 holes", "part0001")
    assert "hole_count" in prompt
    assert "faces_<type>" in prompt

    raw = '''```json
{
  "summary": "Two-step plate",
  "steps": [
    {
      "title": "Base plate",
      "instruction": "Create 100x50x5 mm plate",
      "verify_focus": "plate dimensions",
      "expect": [
        {"key": "bbox_x", "op": "=", "value": 100},
        {"key": "single_solid", "op": "=", "value": true},
        {"key": "bogus_metric", "op": "=", "value": 1},
        {"key": "volume", "op": "approx", "value": 500}
      ]
    },
    {
      "title": "Holes",
      "instruction": "Add 4 corner holes",
      "expect": [
        {"key": "hole_count", "op": "+", "value": 4},
        {"key": "volume", "op": "decrease"},
        {"key": "faces_cylinder", "op": "+", "value": "bad"}
      ]
    }
  ]
}
```'''
    plan = parse_plan_response(raw, "part0001")
    assert plan.steps[0].expect == (
        StepExpectation("bbox_x", "=", 100.0),
        StepExpectation("single_solid", "=", 1.0),
    )
    assert plan.steps[1].expect == (
        StepExpectation("hole_count", "+", 4.0),
        StepExpectation("volume", "decrease", None),
    )
    assert len(plan.notes) == 3
    assert any("bogus_metric" in n for n in plan.notes)
    assert any("approx" in n for n in plan.notes)
    assert any("numeric value required" in n for n in plan.notes)


def test_parse_plan_missing_expect_and_toml_roundtrip(tmp_path) -> None:
    from aturb.agent.construct_plan import load_plan, parse_plan_response, save_plan

    raw = '{"summary": "Simple", "steps": [{"title": "Base", "instruction": "Make box"}]}'
    plan = parse_plan_response(raw, "part0001")
    assert plan.steps[0].expect == ()
    assert plan.notes == ()

    with_expect = parse_plan_response(
        '{"summary": "S", "steps": [{"title": "Base", "instruction": "Box", '
        '"expect": [{"key": "bbox_x", "op": "=", "value": 80}, '
        '{"key": "volume", "op": "increase"}]}]}',
        "part0001",
    )
    path = save_plan(with_expect, tmp_path / "plan.toml")
    loaded = load_plan(path)
    assert loaded.steps[0].expect == with_expect.steps[0].expect
