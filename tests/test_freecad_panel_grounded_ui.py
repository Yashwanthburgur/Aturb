"""Offline tests for the grounded-UI view models and the PySide2 QSS."""

from __future__ import annotations

import re

from clients.freecad_panel.job_view_models import (
    INTENT_UNMEASURED_LABEL,
    TERMINAL_JOB_STATUSES,
    build_grounded_construct_steps,
    build_job_progress_model,
    extract_drift_advisories,
    format_workspace_subtitle,
)
from clients.freecad_panel.theme import PANEL_QSS


def test_job_progress_queued_and_running():
    """Queued and running snapshots expose cancel and stage state."""
    queued = build_job_progress_model(
        {"job_id": "job_1", "kind": "generate", "status": "queued",
         "stage": "", "events": []})
    assert queued.status == "queued"
    assert queued.is_terminal is False
    assert queued.can_cancel is True
    assert queued.stage == "Queued"
    assert queued.step_lines == ()
    assert queued.event_count == 0
    running = build_job_progress_model(
        {"job_id": "job_2", "kind": "generate", "status": "running",
         "stage": "Building",
         "events": [{"status": "running", "title": "Build the plate"}]})
    assert running.can_cancel is True
    assert running.stage == "Building"
    assert running.step_lines == ("[running] Build the plate",)
    assert running.event_count == 1


def test_job_progress_cancelling_disables_cancel():
    """A cancel request while running disables cancel and names the stage."""
    model = build_job_progress_model(
        {"job_id": "job_3", "kind": "generate", "status": "running",
         "stage": "", "cancel_requested": True, "events": []})
    assert model.can_cancel is False
    assert model.stage == "Cancelling..."
    assert model.is_terminal is False


def test_job_progress_terminal_states():
    """Terminal snapshots are not cancellable and carry their error."""
    assert TERMINAL_JOB_STATUSES == frozenset(
        {"succeeded", "failed", "cancelled"})
    for status in ("succeeded", "failed", "cancelled"):
        model = build_job_progress_model(
            {"job_id": "job_4", "kind": "generate", "status": status,
             "stage": "", "events": [],
             "error": "" if status == "succeeded" else "boom"})
        assert model.is_terminal is True
        assert model.can_cancel is False
        assert model.status == status
        assert model.error == ("" if status == "succeeded" else "boom")


def test_job_progress_marks_unmeasured_verify_focus():
    """Free-text verify_focus is never labelled as verified or passed."""
    model = build_job_progress_model(
        {"job_id": "job_5", "kind": "generate", "status": "running",
         "stage": "", "events": [
             {"status": "running", "title": "Verify",
              "payload": {"verify_focus": "holes aligned"}},
             {"status": "running", "title": "Measured",
              "payload": {"verify_focus": "holes aligned",
                          "engineering_delta": {"volume": 1200}}},
         ]})
    assert model.step_lines[0] == f"[running] Verify ({INTENT_UNMEASURED_LABEL})"
    assert model.step_lines[1] == "[running] Measured"
    assert "verified" not in model.step_lines[0].lower()
    assert "passed" not in model.step_lines[0].lower()


def test_grounded_steps_unmeasured_verify_focus_only():
    """A step with only verify_focus is intent, never measured."""
    steps = build_grounded_construct_steps(
        {"steps": [{"step_id": "s1", "title": "Add holes", "status": "ok",
                    "verify_focus": "holes aligned"}]})
    assert len(steps) == 1
    row = steps[0]
    assert row.measured is False
    assert row.verification_label == INTENT_UNMEASURED_LABEL
    assert "passed" not in row.verification_label.lower()
    assert "verified" not in row.verification_label.lower()
    assert "Focus: holes aligned" in row.details


def test_grounded_steps_measured_checks_pass_and_fail():
    """Measured steps report real pass/fail from measured_checks."""
    steps = build_grounded_construct_steps(
        {"steps": [
            {"step_id": "s1", "title": "Add holes", "status": "ok",
             "measured_checks": [{"name": "volume", "status": "pass"},
                                 {"name": "holes", "status": "pass"}]},
            {"step_id": "s2", "title": "Add fillet", "status": "ok",
             "measured_checks": [{"name": "volume", "status": "pass"},
                                 {"name": "fillet", "status": "fail"}]},
        ]})
    assert steps[0].measured is True
    assert steps[0].verification_label == "Measured — passed"
    assert steps[0].details == ("volume: pass", "holes: pass")
    assert steps[1].measured is True
    assert steps[1].verification_label == "Measured — failed"


def test_grounded_steps_measured_change_report():
    """A step with a change_report is measured and reports its facts."""
    steps = build_grounded_construct_steps(
        {"steps": [{"step_id": "s1", "title": "Add holes", "status": "ok",
                    "change_report": {"fact_changes": [["volume", "1000", "1200"]]}}]})
    assert steps[0].measured is True
    assert steps[0].verification_label == "Measured — passed"
    assert "volume: 1000 -> 1200" in steps[0].details


def test_extract_drift_advisories_dict_and_string_entries():
    """Dict entries normalize parameter/category/message; strings pass through."""
    rows = extract_drift_advisories(
        {"drift_advisories": [
            {"parameter": "hole_diameter", "category": "coupled",
             "message": "not mentioned"},
            {"name": "fillet_radius", "kind": "unexpected",
             "reason": "unmentioned"},
            "plain advisory",
        ]})
    assert rows[0].parameter == "hole_diameter"
    assert rows[0].category == "coupled"
    assert rows[0].message == "not mentioned"
    assert rows[1].parameter == "fillet_radius"
    assert rows[1].category == "unexpected"
    assert rows[1].message == "unmentioned"
    assert rows[2].parameter == ""
    assert rows[2].category == "advisory"
    assert rows[2].message == "plain advisory"


def test_extract_drift_advisories_empty_input():
    """Missing or malformed input yields no rows."""
    assert extract_drift_advisories(None) == ()
    assert extract_drift_advisories({}) == ()
    assert extract_drift_advisories({"drift_advisories": "nope"}) == ()
    assert extract_drift_advisories({"drift_advisories": []}) == ()


def test_format_workspace_subtitle():
    """Empty workspaces get the ready message; populated ones get the pair."""
    assert format_workspace_subtitle("", "", has_part=False, empty=True) == (
        "Empty workspace — ready to generate or construct")
    assert format_workspace_subtitle("", "", has_part=False) == (
        "Empty workspace — ready to generate or construct")
    assert format_workspace_subtitle("plt0001", "r0001", has_part=True) == (
        "plt0001 · r0001")
    assert format_workspace_subtitle("plt0001", "", has_part=True) == "plt0001"
    assert format_workspace_subtitle("", "", has_part=True) == "Connected"


def test_panel_qss_selectors_are_scoped_and_cover_the_new_controls():
    """Every selector starts with #AturbDockPanel and the new controls exist."""
    qss = re.sub(r"/\*.*?\*/", "", PANEL_QSS, flags=re.S)
    for rule in qss.split("}"):
        selector = rule.split("{", 1)[0].strip()
        if not selector:
            continue
        for part in selector.split(","):
            part = part.strip()
            assert part.startswith("#AturbDockPanel"), part
    for key in ("QComboBox", "QComboBox QAbstractItemView", "#AturbCancelBtn",
                "#AturbSelectionChip", "#AturbIntentBadge",
                "#AturbFlatPatternBar"):
        assert key in PANEL_QSS
