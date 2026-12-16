"""Visibility hygiene, trace client, and headless Qt activity-card tests."""
from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from aturb.agent.trace import TraceRecorder
from clients.freecad_panel.api_client import AturbClient
from clients.freecad_panel.doc_sync import hide_intermediate_objects
from clients.viewer.server import ViewerServer
from clients.viewer.workspace import load_workspace

ROOT = Path(__file__).resolve().parents[1]


class Obj:
    def __init__(self, type_id, *, name="", in_list=(), shape=True, proxy=None):
        self.TypeId = type_id
        self.Name = name or type_id.split("::")[-1]
        self.Label = self.Name
        self.InList = list(in_list)
        self.Shape = object() if shape else None
        self.Proxy = proxy
        self.ViewObject = SimpleNamespace(Visibility=True)
        self.Tip = None


def test_visibility_hides_inputs_helpers_and_unfold():
    cut = Obj("Part::Cut", name="FinalCut")
    base = Obj("Part::Feature", name="BasePlate", in_list=[cut])
    cutter = Obj("Part::Cylinder", name="Cutter", in_list=[cut])
    body = Obj("PartDesign::Body")
    pad = Obj("PartDesign::Pad", in_list=[body])
    body.Tip = pad
    sketch = Obj("Sketcher::SketchObject", in_list=[pad])
    datum = Obj("App::Plane")
    unfold = Obj("Part::Feature", name="UnfoldSketch")
    doc = SimpleNamespace(
        Objects=[base, cutter, sketch, datum, unfold, body, pad, cut])
    hide_intermediate_objects(doc)
    assert cut.ViewObject.Visibility is True
    assert body.ViewObject.Visibility is True and pad.ViewObject.Visibility is True
    for obj in (base, cutter, sketch, datum, unfold):
        assert obj.ViewObject.Visibility is False


def test_visibility_handles_empty_stub_and_fallback():
    hide_intermediate_objects(SimpleNamespace(Objects=[]))
    hide_intermediate_objects(SimpleNamespace())
    first = Obj("Part::Feature")
    second = Obj("Part::Feature")
    first.InList = [second]
    second.InList = [first]
    hide_intermediate_objects(SimpleNamespace(Objects=[first, second]))
    assert second.ViewObject.Visibility is True
    assert first.ViewObject.Visibility is False


@contextlib.contextmanager
def serving(root: Path):
    server = ViewerServer(load_workspace(root), 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_fetch_trace_against_real_loopback(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    (root / "result.toml").write_text('status = "ok"\npart_id = "p"\n')
    recorder = TraceRecorder(root)
    recorder.record("generate", "llm_request", "request",
                    payload={"prompt_text": "hello"})
    with serving(root) as server:
        payload = AturbClient(server.bound_port).fetch_trace(
            include_prompts=False)
    assert payload["in_progress"] is False
    assert payload["events"][0]["payload"] == {}


def _qt_python():
    try:
        import PySide2  # noqa: F401
        return Path(sys.executable)
    except ImportError:
        pass
    config = ROOT / "aturb.local.toml"
    if not config.is_file():
        return None
    data = tomllib.loads(config.read_text(encoding="utf-8"))
    command = data.get("packs", {}).get("freecad", {}).get("cmd", "")
    executable = Path(command).with_name("python.exe") if command else None
    return executable if executable and executable.is_file() else None


QT_SCRIPT = r'''import json, os, sys, time, types
import PySide2
from PySide2 import QtCore, QtWidgets
sys.modules["PySide"] = PySide2
sys.modules["FreeCAD"] = types.ModuleType("FreeCAD")
sys.modules["FreeCADGui"] = types.ModuleType("FreeCADGui")
from clients.freecad_panel.api_client import AturbClient
from clients.freecad_panel.trace_card import ActivityTraceCard, TracePollController
app = QtWidgets.QApplication([])
panel = QtWidgets.QWidget()
panel._client = AturbClient(int(os.environ["ATURB_TEST_PORT"]))
card = ActivityTraceCard()
controller = TracePollController(panel, card)
controller.refresh()
for _ in range(100):
    app.processEvents()
    if not controller.in_flight:
        break
    time.sleep(0.02)
card._header.setChecked(True)
app.processEvents()
assert card._rows, "trace rows did not render"
row = card._rows[0]
button = row["frame"].findChildren(QtWidgets.QPushButton)[0]
button.click()
app.processEvents()
assert not row["detail"].isHidden()
assert "hello" in row["detail"].toPlainText()
class SlowClient:
    def fetch_trace(self, after=0, include_prompts=True):
        time.sleep(0.15)
        return {"events": [], "latest_seq": 0, "in_progress": True}
panel._client = SlowClient()
controller.start()
worker = controller._worker
controller.poll()
controller.poll()
assert controller.in_flight and worker is controller._worker
for _ in range(100):
    app.processEvents()
    if not controller.in_flight:
        break
    time.sleep(0.02)
assert not controller.in_flight
controller.close()
assert not controller.is_polling
print(json.dumps({"rows": len(card._rows), "detail": True, "guard": True, "stopped": True}))
'''


QT_PLACEHOLDER_SCRIPT = r'''import json, os, sys, types
import PySide2
from PySide2 import QtCore, QtWidgets
sys.modules["PySide"] = PySide2
sys.modules["FreeCAD"] = types.ModuleType("FreeCAD")
sys.modules["FreeCADGui"] = types.ModuleType("FreeCADGui")
from clients.freecad_panel.trace_card import ActivityTraceCard
app = QtWidgets.QApplication([])
card = ActivityTraceCard()
card.show()
app.processEvents()
assert card._placeholder.isVisible(), "placeholder must be visible when empty"
assert not card._body.isVisible(), "body must be hidden when empty"
assert card._header.text() == "Agent Trace"
payload = {"run_id": "run-1", "in_progress": False, "events": [
    {"seq": 1, "ts": "2026-01-01T00:00:00Z", "run_id": "run-1",
     "phase": "edit", "kind": "llm_request", "title": "LLM coder call (attempt 1)",
     "status": "ok", "duration_ms": 1200, "payload": {"prompt_text": "hello"}},
    {"seq": 2, "ts": "2026-01-01T00:00:01Z", "run_id": "run-1",
     "phase": "edit", "kind": "run_done", "title": "Run complete",
     "status": "ok", "duration_ms": 1500, "payload": {}},
]}
card.apply_payload(payload)
app.processEvents()
assert not card._placeholder.isVisible(), "placeholder must hide once events arrive"
assert card._body.isVisible(), "body must be visible once events arrive"
assert len(card._rows) == 2
assert card._header.text().startswith("Agent Trace · Last run · 2 events")
row = card._rows[0]
assert row["frame"].isVisible()
assert row["frame"].height() > 0
button = row["frame"].findChildren(QtWidgets.QPushButton)[0]
button.click()
app.processEvents()
assert not row["detail"].isHidden()
assert "hello" in row["detail"].toPlainText()
card.clear()
app.processEvents()
assert card._placeholder.isVisible()
assert not card._body.isVisible()
print(json.dumps({"placeholder": True, "rows": len(card._rows), "header": card._header.text()}))
'''


@pytest.mark.freecad
def test_offscreen_trace_card_placeholder_and_rows(tmp_path):
    executable = _qt_python()
    if executable is None:
        pytest.skip("PySide2 is not available in a headless Python")
    env = os.environ.copy()
    env.update(QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(ROOT))
    result = subprocess.run([str(executable), "-c", QT_PLACEHOLDER_SCRIPT],
                            cwd=ROOT, env=env, capture_output=True, text=True,
                            timeout=30)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["placeholder"] is True


@pytest.mark.freecad
def test_real_offscreen_activity_card_and_poll_guard(tmp_path):
    executable = _qt_python()
    if executable is None:
        pytest.skip("PySide2 is not available in a headless Python")
    root = tmp_path / "ws"
    root.mkdir()
    (root / "result.toml").write_text('status = "ok"\npart_id = "p"\n')
    recorder = TraceRecorder(root)
    recorder.record("generate", "llm_request", "request",
                    payload={"prompt_text": "hello"})
    with serving(root) as server:
        env = os.environ.copy()
        env.update(QT_QPA_PLATFORM="offscreen", ATURB_TEST_PORT=str(server.bound_port),
                   PYTHONPATH=str(ROOT))
        result = subprocess.run([str(executable), "-c", QT_SCRIPT], cwd=ROOT, env=env,
                                capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.strip().splitlines()
                      [-1])["stopped"] is True
