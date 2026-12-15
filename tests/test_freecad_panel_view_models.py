"""Offline tests for the FreeCAD panel's theme and view models."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from clients.freecad_panel.theme import PANEL_QSS, STATUS_BADGES, badge_spec
from clients.freecad_panel.view_models import (
    build_diff_card_model,
    build_pending_resume_model,
    build_workspace_context,
    format_receipt,
    has_pending_sheet,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PANEL_DIR = REPO_ROOT / "clients" / "freecad_panel"


def test_badge_spec_known_states():
    assert badge_spec("disconnected") == ("Disconnected", "muted")
    assert badge_spec("ready") == ("Connected", "ok")
    assert badge_spec("working") == ("Workspace", "busy")
    assert badge_spec("pending") == ("Pending review", "warn")
    assert badge_spec("question") == ("Question", "info")
    assert badge_spec("error") == ("Error", "err")


def test_badge_spec_unknown_falls_back_to_disconnected():
    assert badge_spec("nonsense") == STATUS_BADGES["disconnected"]
    assert badge_spec("") == STATUS_BADGES["disconnected"]


def test_qss_selectors_are_scoped_to_the_dock():
    qss = re.sub(r"/\*.*?\*/", "", PANEL_QSS, flags=re.S)
    for rule in qss.split("}"):
        selector = rule.split("{", 1)[0].strip()
        if not selector:
            continue
        for part in selector.split(","):
            part = part.strip()
            assert part.startswith("#AturbDockPanel"), part


def test_qss_contains_key_ids():
    for key in (
        "#AturbDockRoot",
        "#AturbStatusPill",
        "#AturbApproveBtn",
        "#AturbRejectBtn",
        "#AturbDiffCard",
        "#AturbWarningBox",
    ):
        assert key in PANEL_QSS


def test_build_workspace_context_empty():
    context = build_workspace_context({}, {})
    assert context.active_revision == ""
    assert context.part_id == ""
    assert context.pending_revision == ""
    assert context.has_part is False
    assert context.history_count == 0


def test_build_workspace_context_active_part():
    manifest = {"status": "ok", "part_id": "bracket"}
    history = {
        "active_revision": "r0001",
        "revisions": [{"id": "r0001"}],
    }
    context = build_workspace_context(manifest, history)
    assert context.active_revision == "r0001"
    assert context.part_id == "bracket"
    assert context.pending_revision == ""
    assert context.has_part is True
    assert context.history_count == 1


def test_build_workspace_context_active_and_pending():
    manifest = {"status": "ok", "part_id": "bracket"}
    history = {
        "active_revision": "r0001",
        "pending_revision": "r0002",
        "revisions": [{"id": "r0001"}, {"id": "r0002"}],
    }
    context = build_workspace_context(manifest, history)
    assert context.active_revision == "r0001"
    assert context.pending_revision == "r0002"
    assert context.history_count == 2


def _real_change_report() -> dict:
    return {
        "param_changes": [["hole_diameter", "10", "12"]],
        "params_added": ["fillet_radius"],
        "params_removed": [],
        "params_unchanged": ["length", "width"],
        "fact_changes": [["volume", "1000", "1200"]],
        "face_type_changes": [["planar", "4", "6"]],
        "dfm_new": ["thin wall"],
        "dfm_resolved": [],
        "warnings": ["drift: hole_diameter not mentioned"],
    }


def test_build_diff_card_model_real_shape():
    payload = {
        "revision_id": "r0002",
        "change_report": _real_change_report(),
        "report_text": "Changed parameters:\n  hole_diameter: 10 -> 12",
    }
    model = build_diff_card_model(payload)
    assert model.revision_id == "r0002"
    assert model.title == "Proposed r0002"
    assert [(r.name, r.before, r.after) for r in model.param_diffs] == [
        ("hole_diameter", "10", "12"),
    ]
    assert [(r.name, r.before, r.after) for r in model.metric_deltas] == [
        ("volume", "1000", "1200"),
    ]
    assert model.warnings == ("drift: hole_diameter not mentioned",)
    assert model.unchanged_count == 2
    assert model.report_text.startswith("Changed parameters:")


def test_build_diff_card_model_missing_report():
    model = build_diff_card_model(
        {"revision_id": "r0003", "change_report": None, "report_text": "raw"})
    assert model.revision_id == "r0003"
    assert model.param_diffs == ()
    assert model.metric_deltas == ()
    assert model.warnings == ()
    assert model.unchanged_count is None
    assert model.report_text == "raw"


def test_build_diff_card_model_empty_payload():
    model = build_diff_card_model({})
    assert model.revision_id == ""
    assert model.title == "Proposed revision"
    assert model.param_diffs == ()
    assert model.report_text == ""


def test_build_pending_resume_model_full_history():
    history = {
        "pending_revision": "r0002",
        "pending_change_report": _real_change_report(),
        "pending_report_text": "raw report",
        "revisions": [
            {"id": "r0001", "instruction": "first"},
            {"id": "r0002", "instruction": "make holes 12mm"},
        ],
    }
    model = build_pending_resume_model(history)
    assert model.revision_id == "r0002"
    assert model.param_diffs[0].name == "hole_diameter"
    assert "Candidate .FCStd is open in FreeCAD for review." in model.report_text
    assert "Instruction: make holes 12mm" in model.report_text
    assert "raw report" in model.report_text


def test_build_pending_resume_model_single_entry():
    model = build_pending_resume_model({"id": "r0007", "instruction": "x"})
    assert model.revision_id == "r0007"
    assert "Instruction: x" in model.report_text


def test_format_receipt():
    assert format_receipt("Approved", "r0002") == "Approved r0002"
    assert format_receipt("Approved", "r0002", "make holes 12mm") == (
        "Approved r0002 — make holes 12mm")
    assert format_receipt("", "") == "Done"


def test_has_pending_sheet_when_the_payload_declares_it():
    payload = {"pending_renders": ["front", "iso", "sheet"]}
    assert has_pending_sheet(payload) is True


def test_has_pending_sheet_is_false_for_a_legacy_payload():
    assert has_pending_sheet({"pending_renders": ["front", "iso"]}) is False
    assert has_pending_sheet({"pending_renders": []}) is False
    assert has_pending_sheet({}) is False
    assert has_pending_sheet({"pending_renders": None}) is False
    assert has_pending_sheet({"pending_renders": "sheet"}) is False
    assert has_pending_sheet(None) is False


def test_panel_files_parse():
    for py_file in sorted(PANEL_DIR.glob("*.py")):
        ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))


def test_no_qt6_nested_enums():
    forbidden = (
        "Qt.Key.",
        "Qt.KeyboardModifier.",
        "Qt.ItemDataRole.",
        "Qt.WidgetAttribute.",
        "Qt.ArrowType.",
        "Qt.ToolButtonStyle.",
        "Qt.AlignmentFlag.",
        "Qt.TextInteractionFlag.",
        "Qt.ScrollBarPolicy.",
        "Qt.FocusPolicy.",
        "QFrame.Shape.",
        "QSizePolicy.Policy.",
        "Qt.AspectRatioMode.",
        "Qt.TransformationMode.",
    )
    for name in ("cards.py", "ui_builder.py", "panel.py"):
        source = (PANEL_DIR / name).read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in source, f"{name}: forbidden Qt 6 nested enum {token}"
