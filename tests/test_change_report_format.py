"""Tests for the plain-text rendering of a change report.

The rendering is pure text, so the tests need no STEP file and no CAD.
"""

from __future__ import annotations

from aturb.agent.change_report import ChangeReport, format_change_report

FULL_REPORT = ChangeReport(
    param_changes=(("HOLE_DIA_MM", "6.0", "8.0"),),
    params_added=("FILLET_MM",),
    params_removed=("CHAMFER_MM",),
    params_unchanged=("LENGTH_MM", "WIDTH_MM"),
    fact_changes=(("volume", "35214.602", "34869.030"),),
    face_type_changes=(("cylinder", 2, 4),),
    dfm_new=("DFM2",),
    dfm_resolved=("DFM1",),
    warnings=("the part is close to the limit",),
)


def test_an_empty_report_says_that_nothing_changed():
    """A report with nothing in it says so and counts no unchanged parameter."""
    assert format_change_report(ChangeReport()) == (
        "No geometric or parameter change was detected.\n"
        "Unchanged parameters: 0")


def test_an_empty_report_still_lists_its_warnings():
    """A report with only context still shows the warnings and the count."""
    report = ChangeReport(
        params_unchanged=("HOLE_DIA_MM", "WIDTH_MM"),
        warnings=("the part is close to the limit",))

    text = format_change_report(report)

    assert text.startswith("No geometric or parameter change was detected.\n")
    assert "Warnings:\n  the part is close to the limit" in text
    assert text.endswith("Unchanged parameters: 2")


def test_a_full_report_lists_every_section_in_order():
    """Every section of a full report is listed in the fixed order."""
    assert format_change_report(FULL_REPORT) == (
        "Changed parameters:\n"
        "  HOLE_DIA_MM  6.0 -> 8.0\n"
        "Added parameters:\n"
        "  FILLET_MM\n"
        "Removed parameters:\n"
        "  CHAMFER_MM\n"
        "Measured changes:\n"
        "  volume  35214.602 -> 34869.030\n"
        "Faces by type:\n"
        "  cylinder  2 -> 4\n"
        "New DFM findings:\n"
        "  DFM2\n"
        "Resolved DFM findings:\n"
        "  DFM1\n"
        "Warnings:\n"
        "  the part is close to the limit\n"
        "Unchanged parameters: 2")


def test_a_partial_report_leaves_out_the_empty_sections():
    """A section with nothing in it is left out of the summary."""
    report = ChangeReport(
        param_changes=(("HOLE_DIA_MM", "6.0", "8.0"),),
        face_type_changes=(("cylinder", 2, 4),))

    text = format_change_report(report)

    assert text == (
        "Changed parameters:\n"
        "  HOLE_DIA_MM  6.0 -> 8.0\n"
        "Faces by type:\n"
        "  cylinder  2 -> 4\n"
        "Unchanged parameters: 0")
    assert "Added parameters:" not in text
    assert "Removed parameters:" not in text
    assert "Measured changes:" not in text
    assert "New DFM findings:" not in text
    assert "Resolved DFM findings:" not in text
    assert "Warnings:" not in text


def test_the_summary_has_no_trailing_newline():
    """The summary is joined by newlines and ends with its last line."""
    text = format_change_report(FULL_REPORT)

    assert not text.endswith("\n")
    assert text.splitlines()[-1] == "Unchanged parameters: 2"
