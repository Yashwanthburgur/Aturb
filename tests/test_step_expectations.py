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
