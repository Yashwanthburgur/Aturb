"""Tests for measuring step expectations from EngineeringReport values (P24-03)."""

from __future__ import annotations

from aturb.agent.construct_plan import StepExpectation
from aturb.agent.step_checks import StepSnapshot, measure_expectation
from aturb.verify.engineering import EngineeringReport


def _eng(
    bbox: tuple[float, float, float] = (100.0, 50.0, 10.0),
    volume: float = 50000.0,
    hole_count: int = 0,
) -> EngineeringReport:
    return EngineeringReport(
        bbox_min=(0.0, 0.0, 0.0),
        bbox_max=bbox,
        bbox_size=bbox,
        volume=volume,
        surface_area=13000.0,
        center_of_mass=(50.0, 25.0, 5.0),
        hole_count=hole_count,
        min_hole_spacing_mm=None,
        min_edge_margin_mm=None,
        dfm_findings=(),
    )


def test_step_one_allows_eq_and_refuses_relative_ops_without_before() -> None:
    after = _eng(bbox=(100.005, 50.0, 10.0), volume=50020.0)
    ok_bbox = measure_expectation(
        StepExpectation("bbox_x", "=", 100.0), None, after)
    assert ok_bbox.passed is True
    assert ok_bbox.measured_before is None
    assert ok_bbox.measured_after == 100.005

    ok_vol = measure_expectation(StepExpectation(
        "volume", "=", 50000.0), None, after)
    assert ok_vol.passed is True

    bad_bbox = measure_expectation(
        StepExpectation("bbox_x", "=", 100.5), None, after)
    assert bad_bbox.passed is False

    for op, val in (("+", 4.0), ("-", 1.0), ("increase", None),
                    ("decrease", None), ("unchanged", None)):
        res = measure_expectation(StepExpectation(
            "hole_count", op, val), None, after)
        assert res.passed is None
        assert "before" in res.note


def test_delta_and_trend_ops_measure_before_and_after() -> None:
    before = _eng(bbox=(100.0, 50.0, 10.0), volume=50000.0, hole_count=2)
    after = _eng(bbox=(100.0, 60.0, 10.0), volume=48000.0, hole_count=6)

    plus_ok = measure_expectation(StepExpectation(
        "hole_count", "+", 4.0), before, after)
    assert plus_ok.passed is True
    assert plus_ok.measured_before == 2.0
    assert plus_ok.measured_after == 6.0

    plus_fail = measure_expectation(StepExpectation(
        "hole_count", "+", 2.0), before, after)
    assert plus_fail.passed is False

    minus_ok = measure_expectation(StepExpectation(
        "volume", "-", 2000.0), before, after)
    assert minus_ok.passed is True

    inc_ok = measure_expectation(StepExpectation(
        "bbox_y", "increase"), before, after)
    assert inc_ok.passed is True

    dec_ok = measure_expectation(StepExpectation(
        "volume", "decrease"), before, after)
    assert dec_ok.passed is True

    same_ok = measure_expectation(StepExpectation(
        "bbox_x", "unchanged"), before, after)
    assert same_ok.passed is True

    same_fail = measure_expectation(
        StepExpectation("bbox_y", "unchanged"), before, after)
    assert same_fail.passed is False


def test_unknown_key_and_missing_after_report_not_measurable() -> None:
    after = _eng()
    unknown = measure_expectation(StepExpectation(
        "bend_count", "=", 2.0), None, after)
    assert unknown.passed is None
    assert unknown.note == "not measurable"

    no_after = measure_expectation(
        StepExpectation("bbox_x", "=", 100.0), None, None)
    assert no_after.passed is None
    assert no_after.note == "not measurable"


def test_step_snapshot_supports_single_solid_and_face_type_counts() -> None:
    before = StepSnapshot(
        engineering=_eng(hole_count=0),
        single_solid=True,
        faces={"plane": 6},
    )
    after = StepSnapshot(
        engineering=_eng(hole_count=4),
        single_solid=True,
        faces={"plane": 6, "cylinder": 4},
    )
    solid_chk = measure_expectation(
        StepExpectation("single_solid", "=", 1.0), before, after,
    )
    assert solid_chk.passed is True
    cyl_chk = measure_expectation(
        StepExpectation("faces_cylinder", "+", 4.0), before, after,
    )
    assert cyl_chk.passed is True
    assert cyl_chk.measured_before == 0.0
    assert cyl_chk.measured_after == 4.0

    no_faces = measure_expectation(
        StepExpectation("faces_cylinder", "=", 4.0), None, _eng(),
    )
    assert no_faces.passed is None
    assert no_faces.note == "not measurable"
