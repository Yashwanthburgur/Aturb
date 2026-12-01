"""Tests for the diff of the measured facts, the findings and the face counts.

The reports are built by hand, so the tests need no STEP file and no CAD.
"""

from __future__ import annotations

import pytest

from aturb.agent.change_report import diff_dfm, diff_face_types, diff_facts
from aturb.verify.engineering import DfmFinding, EngineeringReport


def _report(**overrides) -> EngineeringReport:
    """Return an engineering report whose facts can be overridden."""
    values = {
        "bbox_min": (0.0, 0.0, 0.0),
        "bbox_max": (100.0, 50.0, 10.0),
        "volume": 35214.602,
        "surface_area": 16200.0,
        "center_of_mass": (50.0, 25.0, 5.0),
        "hole_count": 2,
        "min_hole_spacing_mm": 12.5,
        "min_edge_margin_mm": 3.25,
        "dfm_findings": (),
    }
    values.update(overrides)
    size = values.pop("bbox_size", None)
    if size is None:
        low = values["bbox_min"]
        high = values["bbox_max"]
        size = tuple(high[axis] - low[axis] for axis in range(3))
    return EngineeringReport(bbox_size=size, **values)


def _finding(code: str) -> DfmFinding:
    """Return one advisory finding with the given code."""
    return DfmFinding(code, "warn", f"the finding {code}")


def test_two_identical_reports_hold_no_fact_change():
    """A report compared with itself holds no change."""
    report = _report()

    assert diff_facts(report, report) == ()


@pytest.mark.parametrize("field", ["volume", "surface_area"])
def test_a_change_below_the_tolerance_is_not_a_change(field):
    """A difference of no more than the tolerance is the same number."""
    before = _report()
    after = _report(**{field: getattr(before, field) + 5e-7})

    assert diff_facts(before, after) == ()


@pytest.mark.parametrize("field,expected", [
    ("volume", ("volume", "35214.602", "35214.603")),
    ("surface_area", ("surface_area", "16200.000", "16200.001")),
])
def test_a_change_above_the_tolerance_is_reported(field, expected):
    """A difference above the tolerance is reported with three decimals."""
    before = _report()
    after = _report(**{field: getattr(before, field) + 0.001})

    assert diff_facts(before, after) == (expected,)


@pytest.mark.parametrize("axis,expected", [
    (0, ("bbox_x", "100.000", "101.000")),
    (1, ("bbox_y", "50.000", "51.000")),
    (2, ("bbox_z", "10.000", "11.000")),
])
def test_a_bbox_axis_that_changed_is_reported(axis, expected):
    """Each axis of the bounding box is a fact of its own."""
    before = _report()
    size = list(before.bbox_size)
    size[axis] += 1.0
    after = _report(bbox_size=tuple(size))

    assert diff_facts(before, after) == (expected,)


def test_a_hole_count_that_changed_is_reported():
    """The hole count is a whole number and is written as one."""
    before = _report(hole_count=2)
    after = _report(hole_count=4)

    assert diff_facts(before, after) == (("hole_count", "2", "4"),)


def test_a_hole_count_that_stayed_is_not_a_change():
    """The hole count is not a number that a tolerance can soften."""
    before = _report(hole_count=2)
    after = _report(hole_count=2)

    assert diff_facts(before, after) == ()


def test_a_fact_that_stayed_unmeasured_is_not_a_change():
    """A fact that could not be measured in either report did not change."""
    before = _report(min_hole_spacing_mm=None, min_edge_margin_mm=None)
    after = _report(min_hole_spacing_mm=None, min_edge_margin_mm=None)

    assert diff_facts(before, after) == ()


def test_a_fact_that_became_measured_is_reported():
    """A fact that was measured after the change is reported."""
    before = _report(min_hole_spacing_mm=None)
    after = _report(min_hole_spacing_mm=12.5)

    assert diff_facts(before, after) == (
        ("min_hole_spacing_mm", "none", "12.500"),)


def test_a_fact_that_is_no_longer_measured_is_reported():
    """A fact that cannot be measured after the change is reported."""
    before = _report(min_edge_margin_mm=3.25)
    after = _report(min_edge_margin_mm=None)

    assert diff_facts(before, after) == (
        ("min_edge_margin_mm", "3.250", "none"),)


def test_a_custom_tolerance_is_respected():
    """The tolerance of the caller decides what counts as a change."""
    before = _report()
    after = _report(volume=before.volume + 0.5)

    assert diff_facts(before, after, tol_mm=1.0) == ()
    assert diff_facts(before, after, tol_mm=0.1) == (
        ("volume", "35214.602", "35215.102"),)


def test_the_facts_are_reported_in_their_fixed_order():
    """The facts come in the order of the report, not in the order of change."""
    before = _report()
    after = _report(volume=before.volume + 1.0, hole_count=4,
                    min_edge_margin_mm=None)

    assert [name for name, _, _ in diff_facts(before, after)] == [
        "volume", "hole_count", "min_edge_margin_mm"]


def test_two_reports_with_the_same_findings_hold_no_dfm_change():
    """A report compared with itself holds no advisory change."""
    report = _report(dfm_findings=(_finding("DFM1"),))

    assert diff_dfm(report, report) == ((), ())


def test_a_new_and_a_resolved_finding_are_reported():
    """The code that came and the code that went are both reported."""
    before = _report(dfm_findings=(_finding("DFM1"),))
    after = _report(dfm_findings=(_finding("DFM2"),))

    assert diff_dfm(before, after) == (("DFM2",), ("DFM1",))


def test_a_finding_that_stayed_is_in_neither_list():
    """A code that is in both reports is in neither list."""
    before = _report(dfm_findings=(_finding("DFM1"),))
    after = _report(dfm_findings=(_finding("DFM1"), _finding("DFM2")))

    assert diff_dfm(before, after) == (("DFM2",), ())


def test_several_codes_are_sorted():
    """The codes of a list are sorted by their code."""
    before = _report(dfm_findings=())
    after = _report(dfm_findings=(
        _finding("DFM3"), _finding("DFM1"), _finding("DFM2")))

    assert diff_dfm(before, after) == (("DFM1", "DFM2", "DFM3"), ())


def test_a_code_that_is_held_twice_is_counted_once():
    """A code the report holds twice is one code."""
    before = _report(dfm_findings=())
    after = _report(dfm_findings=(_finding("DFM1"), _finding("DFM1")))

    assert diff_dfm(before, after) == (("DFM1",), ())


def test_two_identical_face_counts_hold_no_change():
    """The same counts on both sides hold no change."""
    counts = {"plane": 6, "cylinder": 2}

    assert diff_face_types(counts, counts) == ()


def test_two_empty_face_counts_hold_no_change():
    """Two shapes that hold no face at all hold no change."""
    assert diff_face_types({}, {}) == ()


def test_a_missing_key_and_a_zero_count_are_the_same():
    """A surface type that is missing has a count of zero."""
    assert diff_face_types({"plane": 6}, {"plane": 6, "sphere": 0}) == ()


def test_a_face_count_that_changed_is_reported():
    """A surface type whose count changed is reported."""
    before = {"plane": 6, "cylinder": 2}
    after = {"plane": 6, "cylinder": 4}

    assert diff_face_types(before, after) == (("cylinder", 2, 4),)


def test_a_surface_type_that_came_is_reported():
    """A surface type that one shape does not hold has a count of zero."""
    before = {"plane": 6}
    after = {"plane": 6, "sphere": 8}

    assert diff_face_types(before, after) == (("sphere", 0, 8),)


def test_a_surface_type_that_went_is_reported():
    """A surface type that is gone is reported with a count of zero."""
    before = {"plane": 6, "torus": 4}
    after = {"plane": 6}

    assert diff_face_types(before, after) == (("torus", 4, 0),)


def test_several_face_count_changes_are_sorted():
    """The changes come in the alphabetical order of the surface type."""
    before = {"plane": 6, "cylinder": 2, "torus": 4}
    after = {"plane": 6, "cylinder": 4, "sphere": 8}

    assert diff_face_types(before, after) == (
        ("cylinder", 2, 4), ("sphere", 0, 8), ("torus", 4, 0))
