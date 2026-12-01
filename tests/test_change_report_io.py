"""Tests for the TOML persistence of a change report.

The report is pure data, so the tests need no STEP file and no CAD. A report
is written to ``change_report.toml`` in a revision folder and read back from
there, and a broken file is refused instead of being half-understood.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from aturb.agent import change_report
from aturb.agent.change_report import (
    CHANGE_REPORT_FILE,
    ChangeReport,
    read_change_report,
    write_change_report,
)
from aturb.agent.revisions import RevisionError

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

AWKWARD_TEXT = 'he said "hi" at C:\\parts\nand then he left'


def test_an_empty_report_survives_the_round_trip(tmp_path):
    """A report with nothing in it is written and read back unchanged."""
    write_change_report(tmp_path, ChangeReport())

    assert read_change_report(tmp_path) == ChangeReport()


def test_a_full_report_survives_the_round_trip(tmp_path):
    """Every field of a full report survives the round trip through the file."""
    write_change_report(tmp_path, FULL_REPORT)

    assert read_change_report(tmp_path) == FULL_REPORT


def test_awkward_text_survives_the_round_trip(tmp_path):
    """Quotes, backslashes and newlines survive the round trip."""
    report = ChangeReport(
        param_changes=(("NOTE", AWKWARD_TEXT, AWKWARD_TEXT),),
        warnings=(AWKWARD_TEXT,),
    )

    write_change_report(tmp_path, report)

    assert read_change_report(tmp_path) == report


def test_the_written_file_sits_in_the_revision_folder(tmp_path):
    """The report is written under its own name and is there afterwards."""
    path = write_change_report(tmp_path, FULL_REPORT)

    assert path == tmp_path / CHANGE_REPORT_FILE
    assert path.exists()


def test_a_folder_without_a_report_reads_as_none(tmp_path):
    """A revision folder that holds no report gives None."""
    assert read_change_report(tmp_path) is None


def test_writing_again_replaces_the_old_report(tmp_path):
    """A second write replaces the file and leaves no old text behind."""
    write_change_report(tmp_path, FULL_REPORT)

    write_change_report(tmp_path, ChangeReport())

    assert read_change_report(tmp_path) == ChangeReport()
    text = (tmp_path / CHANGE_REPORT_FILE).read_text(encoding="utf-8")
    assert "HOLE_DIA_MM" not in text


def test_the_file_holds_one_line_per_field(tmp_path):
    """The file holds one line per field, in the order of the report."""
    path = write_change_report(tmp_path, FULL_REPORT)

    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()

    assert [line.split(" = ")[0]
            for line in lines] == list(FULL_REPORT.to_dict())
    assert text.endswith("\n")


def test_the_face_type_changes_are_written_as_one_toml_array(tmp_path):
    """The mixed face-type entries are written as a single TOML array."""
    path = write_change_report(tmp_path, FULL_REPORT)

    assert 'face_type_changes = [["cylinder", 2, 4]]' in path.read_text(
        encoding="utf-8")


def test_a_file_that_is_not_valid_toml_is_refused(tmp_path):
    """A corrupt report file is refused with a RevisionError."""
    (tmp_path / CHANGE_REPORT_FILE).write_text(
        "this is not toml at all\n", encoding="utf-8")

    with pytest.raises(RevisionError) as excinfo:
        read_change_report(tmp_path)

    assert CHANGE_REPORT_FILE in str(excinfo.value)
    assert isinstance(excinfo.value, ValueError)


def test_a_report_with_a_wrong_shape_is_refused(tmp_path):
    """A report whose entries do not hold three values is refused."""
    (tmp_path / CHANGE_REPORT_FILE).write_text(
        'param_changes = [["HOLE_DIA_MM", "6.0"]]\n', encoding="utf-8")

    with pytest.raises(RevisionError) as excinfo:
        read_change_report(tmp_path)

    assert isinstance(excinfo.value, ValueError)


def test_the_write_goes_through_the_atomic_writer(tmp_path, monkeypatch):
    """The report is written with the shared atomic writer."""
    calls: list[tuple[Path, str]] = []
    original = change_report.atomic_write_text

    def spy(path, text, **kwargs):
        calls.append((Path(path), text))
        return original(path, text, **kwargs)

    monkeypatch.setattr(change_report, "atomic_write_text", spy)

    path = write_change_report(tmp_path, FULL_REPORT)

    assert len(calls) == 1
    assert calls[0][0] == path
    assert calls[0][1].endswith("\n")


def test_no_temporary_file_is_left_behind(tmp_path):
    """The atomic write leaves no temporary file in the revision folder."""
    write_change_report(tmp_path, FULL_REPORT)

    assert sorted(child.name for child in tmp_path.iterdir()) == [
        CHANGE_REPORT_FILE]
