"""Offline tests for the dock-panel spec client and DrawingSpecCard."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from PIL import Image

from aturb.agent.types import ModelResponse
from clients.freecad_panel.api_client import AturbClient
from clients.viewer.server import ViewerServer
from clients.viewer.spec_api import SpecService
from clients.viewer.workspace import load_workspace

ROOT = Path(__file__).resolve().parents[1]

REPLY = """SUMMARY: Rectangular plate
NOTES:
material: unknown
thickness_mm: unknown
units: mm
projection_angle: unknown
scale: unknown
hole_count: unknown
hole_diameters_mm: none
UNKNOWN: projection_angle | Which projection angle is shown?
"""


class _Vision:
    def complete(self, request):
        return ModelResponse(REPLY, 100, 50)


def _workspace(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "result.toml").write_text(
        'status = "ok"\npart_id = "part0001"\nstop_reason = "built"\n'
        'is_single_solid = true\nbbox_size = [70.0, 40.0, 2.0]\nhole_count = 0\nholes = []\n',
        encoding="utf-8")
    return root


def test_client_spec_methods_against_real_viewer(tmp_path):
    root = _workspace(tmp_path / "ws")
    drawing = tmp_path / "sheet.png"
    Image.new("RGB", (32, 32), (220, 220, 220)).save(drawing, format="PNG")
    service = SpecService(config_loader=lambda: {"agent": {"model": "fake"}},
                          client_factory=lambda settings: _Vision())
    calls = []

    def construct(workspace, options):
        calls.append(options)
        return None, {"status": "ok", "spec_checks": []}

    server = ViewerServer(load_workspace(root), 0, spec_service=service,
                          construct_handler=construct)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = AturbClient(server.bound_port)
        assert client.fetch_spec() == {"present": False}
        result = client.read_drawing(drawing)
        assert result["status"] == "ok" and result["spec"]["status"] == "pending"
        result = client.confirm_spec(overrides={"projection_angle": "third"})
        assert result["spec"]["status"] == "confirmed"
        result = client.construct_part(None, use_confirmed_spec=True)
        assert result["status"] == "ok"
        assert calls[0]["use_confirmed_spec"] is True and calls[0]["prompt"] == ""
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _qt_python():
    try:
        import PySide2  # noqa: F401
        return Path(sys.executable)
    except ImportError:
        pass
    candidates = []
    command = os.environ.get("ATURB_FREECAD_CMD", "")
    if command:
        candidates.append(Path(command).with_name("python.exe"))
    for root in (Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
                 Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))):
        candidates.extend(root.glob("FreeCAD*/bin/python.exe"))
    return next((path for path in candidates if path.is_file()), None)


QT_SCRIPT = r'''import json, sys, types
import PySide2
from PySide2 import QtWidgets
sys.modules["PySide"] = PySide2
sys.modules["FreeCAD"] = types.ModuleType("FreeCAD")
sys.modules["FreeCADGui"] = types.ModuleType("FreeCADGui")
from clients.freecad_panel.spec_card import DrawingSpecCard, spec_check_lines
app = QtWidgets.QApplication([])
card = DrawingSpecCard()
assert card._badge.text() == "No drawing"
assert not card.build_enabled()
pending = {"present": True, "spec": {
    "status": "pending", "summary": "Plate",
    "notes": {"material": "MS", "units": "mm", "projection_angle": "unknown"},
    "dimensions": [{"id": "overall_length", "feature": "length", "value": 70.0}],
    "unknowns": [{"id": "u1", "field": "material", "question": "Which alloy?",
                  "resolved_answer": ""}]},
    "issues": [{"severity": "warning", "code": "PROJECTION_UNKNOWN", "message": "confirm"}],
    "spec_checks": []}
card.set_spec(pending)
assert card._badge.text() == "Pending confirmation"
assert not card.build_enabled()
assert card._projection.currentText() == "unknown"
edit = card.findChild(QtWidgets.QLineEdit, "spec_unknown_u1")
assert edit is not None
card._projection.setCurrentText("third")
edit.setText("MS")
assert card.collect_confirmation() == {"overrides": {"projection_angle": "third"},
                                      "answers": {"u1": "MS"}, "allow_unresolved": False}
confirmed = {"present": True, "spec": dict(pending["spec"]), "issues": [], "spec_checks": [
    {"name": "single_solid", "passed": True, "expected": "True", "actual": "True"}]}
confirmed["spec"]["status"] = "confirmed"
confirmed["spec"]["unknowns"] = [dict(pending["spec"]["unknowns"][0])]
confirmed["spec"]["unknowns"][0]["resolved_answer"] = "MS"
card.set_spec(confirmed)
assert card._badge.text() == "Confirmed" and card.build_enabled()
assert "[PASS] single_solid" in card._checks.text()
assert spec_check_lines(confirmed)[0].startswith("[PASS]")
card.set_busy(True)
assert not card.build_enabled()
card.set_busy(False)
assert card.build_enabled()
card.close()
app.processEvents()
print(json.dumps({"confirmed": True, "checks": len(confirmed["spec_checks"])}))
'''


def _pending_payload():
    return {"present": True, "spec": {
        "status": "pending", "summary": "Plate",
        "notes": {"material": "MS", "units": "mm", "projection_angle": "unknown"},
        "dimensions": [{"id": "overall_length", "feature": "length", "value": 70.0}],
        "unknowns": [{"id": "u1", "field": "material", "question": "Which alloy?",
                      "resolved_answer": ""}]},
            "issues": [{"severity": "warning", "code": "PROJECTION_UNKNOWN", "message": "confirm"}],
            "spec_checks": []}


def test_drawing_spec_card_states_and_collection():
    try:
        import PySide2
    except ImportError:
        executable = _qt_python()
        if executable is None:
            pytest.skip("PySide2 is not available in a headless Python")
        env = os.environ.copy()
        env.update(QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(ROOT))
        result = subprocess.run([str(executable), "-c", QT_SCRIPT], cwd=ROOT, env=env,
                                capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout.strip().splitlines()[-1]) == {
            "confirmed": True, "checks": 1}
        return
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.modules["PySide"] = PySide2
    from clients.freecad_panel.spec_card import DrawingSpecCard, spec_check_lines
    app = PySide2.QtWidgets.QApplication.instance() or PySide2.QtWidgets.QApplication([])
    card = DrawingSpecCard()
    try:
        assert card._badge.text() == "No drawing"
        assert not card.build_enabled()
        pending = _pending_payload()
        card.set_spec(pending)
        assert card._badge.text() == "Pending confirmation"
        assert not card.build_enabled()
        assert card._projection.currentText() == "unknown"
        edit = card.findChild(PySide2.QtWidgets.QLineEdit, "spec_unknown_u1")
        assert edit is not None
        card._projection.setCurrentText("third")
        edit.setText("MS")
        collected = card.collect_confirmation()
        assert collected == {"overrides": {"projection_angle": "third"},
                             "answers": {"u1": "MS"}, "allow_unresolved": False}
        confirmed = _pending_payload()
        confirmed["spec"]["status"] = "confirmed"
        confirmed["spec"]["unknowns"][0]["resolved_answer"] = "MS"
        confirmed["spec_checks"] = [{"name": "single_solid", "passed": True,
                                     "expected": "True", "actual": "True"}]
        card.set_spec(confirmed)
        assert card._badge.text() == "Confirmed" and card.build_enabled()
        assert "[PASS] single_solid" in card._checks.text()
        assert spec_check_lines(confirmed)[0].startswith("[PASS]")
        card.set_busy(True)
        assert not card.build_enabled()
        card.set_busy(False)
        assert card.build_enabled()
    finally:
        card.close()
        app.processEvents()


def test_spec_card_has_no_qt6_nested_enums():
    forbidden = ("Qt.Key.", "Qt.ItemDataRole.", "Qt.WidgetAttribute.",
                 "Qt.AlignmentFlag.", "Qt.ScrollBarPolicy.", "QFrame.Shape.")
    for name in ("spec_card.py", "ui_builder.py"):
        text = (Path(__file__).resolve(
        ).parents[1] / "clients" / "freecad_panel" / name).read_text()
        for token in forbidden:
            assert token not in text, f"{name}: {token}"
