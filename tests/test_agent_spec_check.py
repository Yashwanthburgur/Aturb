"""Deterministic drawing consistency and spec-derived measured checks."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from aturb.agent.spec import (
    DrawingSpec,
    SpecChain,
    SpecDimension,
    SpecNotes,
    SpecUnknown,
)
from aturb.agent.spec_check import (
    check_spec_consistency,
    reconcile_specs,
    verify_against_spec,
    verify_result_manifest,
)
from aturb.verify.engineering import EngineeringReport


def _dim(identifier, value=10.0, unit="mm"):
    return SpecDimension(identifier, identifier.replace("_", " "), value, unit)


def _spec(*, status="confirmed", projection="third", dimensions=None, notes=None,
          chains=(), unknowns=()):
    return DrawingSpec(status, "sheet.png", "Plate",
                       notes or SpecNotes(projection_angle=projection),
                       tuple(dimensions or ()), tuple(chains), tuple(unknowns))


def _chain_spec(total=70):
    dims = (_dim("left", 15), _dim("span", 40),
            _dim("right", 15), _dim("total", total))
    return _spec(dimensions=dims, chains=(SpecChain("total", ("left", "span", "right")),))


@dataclass(frozen=True)
class _MeasuredReport(EngineeringReport):
    hole_diameters_mm: tuple[float, ...] = (5, 10)


def _report(size=(70, 40, 2), holes=2, diameters=(5, 10)):
    return _MeasuredReport(
        bbox_min=(0, 0, 0), bbox_max=size, bbox_size=size, volume=5000,
        surface_area=1000, center_of_mass=(35, 20, 1), hole_count=holes,
        min_hole_spacing_mm=20, min_edge_margin_mm=5, dfm_findings=(),
        hole_diameters_mm=diameters)


def _measured_spec(unit="mm", scale=1.0):
    dims = (_dim("overall_length", 70 * scale, unit),
            _dim("overall_width", 40 * scale, unit),
            _dim("overall_height", 2 * scale, unit))
    notes = SpecNotes(projection_angle="third", hole_count=2,
                      hole_diameters_mm=(5, 10))
    return _spec(dimensions=dims, notes=notes)


def test_consistency_valid_chain_and_mismatch():
    assert not [issue for issue in check_spec_consistency(_chain_spec())
                if issue.code == "CHAIN_MISMATCH"]
    issues = check_spec_consistency(_chain_spec(75))
    mismatch = next(issue for issue in issues if issue.code ==
                    "CHAIN_MISMATCH")
    assert mismatch.severity == "error"
    assert "expected 75 mm" in mismatch.message and "sum is 70 mm" in mismatch.message


def test_consistency_projection_duplicate_and_unit_warnings():
    spec = _spec(projection="unknown", dimensions=(
        _dim("d"), _dim("d"), _dim("inch", 2, "in")))
    issues = check_spec_consistency(spec)
    codes = {issue.code for issue in issues}
    assert {"PROJECTION_UNKNOWN", "DUPLICATE_DIMENSION",
            "MIXED_LINEAR_UNITS"} <= codes
    assert next(issue for issue in issues if issue.code ==
                "PROJECTION_UNKNOWN").severity == "warning"


def test_consistency_hole_and_thickness_sanity():
    notes = SpecNotes(projection_angle="third", thickness_mm=501,
                      hole_count=-1, hole_diameters_mm=(0, 5))
    codes = {issue.code for issue in check_spec_consistency(
        _spec(notes=notes))}
    assert {"THICKNESS", "HOLE_COUNT", "HOLE_DIAMETER"} <= codes


def test_reconcile_identical_passes_upgrades_confidence():
    first = _spec(status="pending", dimensions=(_dim("d", 10),))
    result = reconcile_specs(first, first)
    assert result.status == "pending"
    assert result.dimensions[0].confidence == "high"
    assert result.unknowns == ()


def test_reconcile_disagreement_creates_questions_not_guesses():
    first = _spec(status="pending", projection="first",
                  dimensions=(_dim("d", 70),))
    second = _spec(status="pending", projection="third",
                   dimensions=(_dim("d", 75), _dim("other", 5)))
    result = reconcile_specs(first, second)
    fields = {item.field for item in result.unresolved_unknowns}
    assert "dim:d" in fields and "dim:other" in fields and "projection_angle" in fields
    assert result.notes.projection_angle == "unknown"
    assert all(dim.confidence == "low" for dim in result.dimensions)
    question = next(
        item.question for item in result.unknowns if item.field == "dim:d")
    assert "70 mm" in question and "75 mm" in question


def test_reconcile_pairs_renamed_matching_dimensions():
    first = _spec(status="pending", dimensions=(
        _dim("plate_width", 80), _dim("plate_height", 40),
        _dim("hole_diameter", 6)))
    second = _spec(status="pending", dimensions=(
        _dim("overall_width", 80), _dim("overall_height", 40),
        _dim("through_hole_diameter", 6)))
    result = reconcile_specs(first, second)
    assert len(result.dimensions) == 3
    assert {dim.id for dim in result.dimensions} == {
        "overall_width", "overall_height", "hole_diameter"}
    assert result.unknowns == ()


def test_reconcile_does_not_pair_exclusive_categories_or_value_mismatch():
    first = _spec(status="pending", dimensions=(
        _dim("hole_diameter", 6), _dim("length", 80)))
    second = _spec(status="pending", dimensions=(
        _dim("thickness", 6), _dim("length", 85)))
    result = reconcile_specs(first, second)
    assert {dim.id for dim in result.dimensions} == {
        "hole_diameter", "thickness", "length"}
    fields = {item.field for item in result.unknowns}
    assert {"dim:hole_diameter", "dim:thickness", "dim:length"} <= fields
    assert all(dim.confidence == "low" for dim in result.dimensions)


def test_reconcile_deduplicates_same_field_unknowns():
    first = _spec(status="pending", unknowns=(
        SpecUnknown("u1", "hole_positions", "Where are the holes?"),))
    second = _spec(status="pending", unknowns=(
        SpecUnknown("u1", "hole_positions", "Where are the holes exactly?"),))
    result = reconcile_specs(first, second)
    fields = [item.field for item in result.unknowns]
    assert fields.count("hole_positions") == 1
    assert result.unknowns[0].question == "Where are the holes?"


def test_verify_engineering_report_pass_and_fail():
    spec = _measured_spec()
    passed = verify_against_spec(spec, _report(), True)
    assert all(result.passed for result in passed)
    failed = verify_against_spec(
        spec, _report(size=(69, 40, 2), holes=1, diameters=(5, 6)), False)
    by_name = {result.name: result for result in failed}
    assert not by_name["single_solid"].passed
    assert not by_name["envelope_bbox_x"].passed
    assert not by_name["hole_count"].passed
    assert not by_name["hole_diameters"].passed


def test_verify_hole_diameters_and_inch_conversion():
    spec = _measured_spec(unit="in", scale=1 / 25.4)
    report = SimpleNamespace(bbox_size=(70, 40, 2), hole_count=2,
                             hole_diameters_mm=(10, 5))
    assert all(result.passed for result in verify_against_spec(
        spec, report, True))
    bad = SimpleNamespace(bbox_size=(70, 40, 2), hole_count=2,
                          hole_diameters_mm=(5, 6))
    results = verify_against_spec(spec, bad, True)
    assert not next(result for result in results if result.name ==
                    "hole_diameters").passed


def test_verify_real_result_manifest_pass_and_fail(tmp_path):
    spec = _measured_spec()
    path = tmp_path / "result.toml"
    path.write_text(
        'status = "ok"\nis_single_solid = true\nbbox_size = [70.0, 40.0, 2.0]\n'
        'hole_count = 2\nholes = [{ diameter = 5.0, x = 1.0, y = 1.0 },'
        ' { diameter = 10.0, x = 2.0, y = 2.0 }]\n', encoding="utf-8")
    assert all(result.passed for result in verify_result_manifest(spec, path))
    path.write_text(path.read_text(encoding="utf-8").replace(
        "is_single_solid = true", "is_single_solid = false").replace(
            "hole_count = 2", "hole_count = 1").replace(
                "diameter = 10.0", "diameter = 6.0"), encoding="utf-8")
    results = verify_result_manifest(spec, tmp_path)
    assert not next(result for result in results if result.name ==
                    "single_solid").passed
    assert not next(
        result for result in results if result.name == "hole_count").passed
    assert not next(
        result for result in results if result.name == "hole_diameters").passed


def test_verify_refuses_pending_spec():
    with pytest.raises(ValueError, match="confirmed"):
        verify_against_spec(_spec(status="pending"), _report(), True)
