"""Tests for the change report built from two revision folders.

The revisions are written by hand in a temporary folder, so the tests need no
workspace, no model and no history.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from build123d import Box, export_step, fillet

from aturb.agent.change_report import build_change_report

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_STEP = REPO_ROOT / "packs" / "stub" / "fixtures" / "plate_2holes.step"

SOURCE = """# --- PARAMS ---
LENGTH_MM = 120.0
WIDTH_MM = 80.0
THICKNESS_MM = 10.0
# --- END PARAMS ---
"""

MANIFEST = (
    'status = "ok"\n'
    "is_valid = true\n"
    "is_single_solid = true\n"
    'part_file = "part.py"\n'
    'step_file = "part.step"\n'
)


def _revision(folder: Path, source: str, step: Path) -> Path:
    """Write one revision folder with a manifest, a source and a STEP file."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "part.py").write_text(source, encoding="utf-8")
    shutil.copy(step, folder / "part.step")
    (folder / "result.toml").write_text(MANIFEST, encoding="utf-8")
    return folder


def test_a_changed_parameter_is_reported(tmp_path):
    """A changed parameter is reported and the other parameters are unchanged."""
    parent = _revision(tmp_path / "parent", SOURCE, FIXTURE_STEP)
    candidate = _revision(
        tmp_path / "candidate", SOURCE.replace("120.0", "140.0"), FIXTURE_STEP)

    report = build_change_report(parent, candidate)

    assert report.param_changes == (("LENGTH_MM", "120.0", "140.0"),)
    assert report.params_unchanged == ("THICKNESS_MM", "WIDTH_MM")
    assert report.params_added == ()
    assert report.params_removed == ()
    assert report.fact_changes == ()
    assert report.face_type_changes == ()
    assert report.dfm_new == ()
    assert report.dfm_resolved == ()
    assert report.warnings == ()


def test_a_filleted_box_reports_curved_faces_and_a_smaller_volume(tmp_path):
    """A filleted box has curved faces and a smaller volume than a plain box."""
    box = tmp_path / "box.step"
    rounded = tmp_path / "rounded.step"
    export_step(Box(10, 10, 10), box)
    export_step(fillet(Box(10, 10, 10).edges(), radius=2), rounded)
    parent = _revision(tmp_path / "parent", SOURCE, box)
    candidate = _revision(tmp_path / "candidate", SOURCE, rounded)

    report = build_change_report(parent, candidate)

    assert ("volume", "1000.000", "907.705") in report.fact_changes
    assert report.face_type_changes == (
        ("cylinder", 0, 12), ("sphere", 0, 8))


def test_a_parent_without_a_step_file_is_refused(tmp_path):
    """A parent revision whose STEP file is gone is refused."""
    parent = _revision(tmp_path / "parent", SOURCE, FIXTURE_STEP)
    candidate = _revision(tmp_path / "candidate", SOURCE, FIXTURE_STEP)
    (parent / "part.step").unlink()

    with pytest.raises(ValueError, match="parent"):
        build_change_report(parent, candidate)


def test_a_candidate_without_a_step_file_is_refused(tmp_path):
    """A candidate revision whose STEP file is gone is refused."""
    parent = _revision(tmp_path / "parent", SOURCE, FIXTURE_STEP)
    candidate = _revision(tmp_path / "candidate", SOURCE, FIXTURE_STEP)
    (candidate / "part.step").unlink()

    with pytest.raises(ValueError, match="candidate"):
        build_change_report(parent, candidate)


def test_a_candidate_with_a_corrupt_step_file_is_refused(tmp_path):
    """A candidate revision whose STEP file cannot be read is refused."""
    parent = _revision(tmp_path / "parent", SOURCE, FIXTURE_STEP)
    candidate = _revision(tmp_path / "candidate", SOURCE, FIXTURE_STEP)
    (candidate / "part.step").write_text("not a STEP file", encoding="utf-8")

    with pytest.raises(ValueError, match="candidate"):
        build_change_report(parent, candidate)


def test_a_step_file_that_leaves_the_revision_is_refused(tmp_path):
    """A parent revision whose STEP file is outside it is refused."""
    parent = _revision(tmp_path / "parent", SOURCE, FIXTURE_STEP)
    candidate = _revision(tmp_path / "candidate", SOURCE, FIXTURE_STEP)
    (parent / "result.toml").write_text(
        MANIFEST.replace('"part.step"', '"../escape.step"'), encoding="utf-8")

    with pytest.raises(ValueError, match="parent"):
        build_change_report(parent, candidate)
