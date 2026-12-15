"""Regression tests for the FreeCAD panel Connect workflow."""

from __future__ import annotations

import ast
import contextlib
import json
import os
import socket
import subprocess
import sys
import tomllib
import types
from pathlib import Path

import pytest

from aturb.agent.revisions import ensure_history
from clients.freecad_panel.api_client import AturbClient
from clients.freecad_panel.connect_flow import fail_connection, fetch_connection
from clients.freecad_panel.doc_sync import DocumentSync
from clients.viewer.server import ViewerServer, serve_in_thread
from clients.viewer.workspace import load_workspace

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCAL_CONFIG = REPO_ROOT / "aturb.local.toml"


def _workspace(root: Path) -> Path:
    root.mkdir()
    (root / "project/parts").mkdir(parents=True)
    (root / "project/out").mkdir(parents=True)
    (root / "project/parts/part.py").write_text("# test\n", encoding="utf-8")
    (root / "project/out/part.FCStd").write_bytes(b"native")
    (root / "project/out/part.dxf").write_bytes(b"0\nEOF\n")
    (root / "result.toml").write_text("""status = "ok"
part_id = "dks0001"
stop_reason = "built"
is_valid = true
is_single_solid = true
part_file = "project/parts/part.py"
native_file = "project/out/part.FCStd"
[flat_pattern]
status = "ok"
flat_length_mm = 100.0
flat_width_mm = 50.0
thickness_mm = 2.0
bend_count = 2
k_factor = 0.5
method = "test"
dxf = "project/out/part.dxf"
""", encoding="utf-8")
    ensure_history(root)
    return root


@contextlib.contextmanager
def _serving(workspace: Path):
    server = ViewerServer(load_workspace(workspace), 0)
    thread = serve_in_thread(server)
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_connect_starts_worker_from_outer_slot():
    tree = ast.parse(
        (REPO_ROOT / "clients/freecad_panel/panel.py").read_text())
    panel = next(node for node in tree.body if isinstance(node, ast.ClassDef))
    slot = next(node for node in panel.body if isinstance(node, ast.FunctionDef)
                and node.name == "_on_connect")
    assert not any(isinstance(node, ast.FunctionDef) for node in slot.body)
    assert any(isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
               and isinstance(node.value.func, ast.Attribute)
               and node.value.func.attr == "_run_async" for node in slot.body)


def test_fetch_connection_against_real_server(tmp_path):
    workspace = _workspace(tmp_path / "workspace")
    panel = types.SimpleNamespace(
        _doc_sync=DocumentSync(app=object(), cache_dir=tmp_path / "cache"),
        _download_sheet=lambda *args: None)
    with _serving(workspace) as server:
        result = fetch_connection(panel, server.bound_port)
        assert result["manifest"]["part_id"] == "dks0001"
        assert result["history"]["active_revision"] == "r0001"
        assert result["active_path"].read_bytes() == b"native"
        assert result["pending_id"] is None
        data, filename = AturbClient(
            server.bound_port).fetch_flat_pattern_dxf()
        assert data == b"0\nEOF\n"
        assert filename == "dks0001_flat.dxf"


def test_document_open_error_is_visible_logged_and_retryable(monkeypatch):
    messages = []
    console = types.SimpleNamespace(PrintError=messages.append)
    monkeypatch.setitem(sys.modules, "FreeCAD",
                        types.SimpleNamespace(Console=console))
    cards = types.SimpleNamespace(ErrorCard=lambda message: ("error", message))
    monkeypatch.setitem(sys.modules, "clients.freecad_panel.cards", cards)
    label = types.SimpleNamespace(text="")
    label.setText = lambda text: setattr(label, "text", text)
    panel = types.SimpleNamespace(
        _client=object(), _connection_status=label, cards=[])
    panel._refresh_header = lambda: None
    panel._add_card = panel.cards.append
    panel._set_badge = lambda state: setattr(panel, "badge", state)
    panel._set_busy = lambda busy: setattr(panel, "busy", busy)
    try:
        raise RuntimeError("document open failed")
    except RuntimeError as exc:
        fail_connection(panel, exc)
    assert panel._client is None
    assert panel._connection_status.text == "Connection failed: document open failed"
    assert panel.cards == [("error", "document open failed")]
    assert panel.badge == "error" and panel.busy is False
    assert "Traceback" in messages[0] and "document open failed" in messages[0]


def _freecad_python() -> Path | None:
    if not LOCAL_CONFIG.is_file():
        return None
    config = tomllib.loads(LOCAL_CONFIG.read_text(encoding="utf-8"))
    command = config.get("packs", {}).get("freecad", {}).get("cmd", "")
    executable = Path(command).with_name("python.exe") if command else None
    return executable if executable and executable.is_file() else None


QT_SCRIPT = r"""import json, os, sys, types; from pathlib import Path
sys.path.insert(0, os.environ["ATURB_TEST_REPO"]); import PySide2
from PySide2 import QtCore, QtWidgets
sys.modules["PySide"] = PySide2; app = QtWidgets.QApplication([]); errors = []
fc = types.ModuleType("FreeCAD")
fc.getUserAppDataDir = lambda: os.environ["ATURB_TEST_CACHE"]
fc.Console = types.SimpleNamespace(PrintError=errors.append)
class Doc: Name = "Doc1"; Label = "Doc1"; Objects = []
def open_document(path):
    if fc.fail_open:
        raise RuntimeError("document open failed")
    return Doc()
fc.fail_open = False; fc.openDocument = open_document
fc.listDocuments = lambda: {}; fc.closeDocument = lambda name: None
fc.setActiveDocument = lambda name: None; sys.modules["FreeCAD"] = fc
gui = types.ModuleType("FreeCADGui"); gui.setActiveDocument = lambda name: None
gui.updateGui = lambda: None; gui.ActiveDocument = None
sys.modules["FreeCADGui"] = gui; from clients.freecad_panel.panel import AturbPanel
panel = AturbPanel(); result = {}
def snapshot():
    return {"status": panel._connection_status.text(), "badge": panel._status_pill.text(),
            "enabled": panel._connect_btn.isEnabled(), "busy": panel._active_worker is not None}
def poll(done):
    if panel._active_worker is None:
        done()
    else: QtCore.QTimer.singleShot(100, lambda: poll(done))
def finish():
    result["doc_error"] = snapshot(); result["errors"] = errors
    result["cards"] = [type(panel._feed_layout.itemAt(i).widget()).__name__
                       for i in range(panel._feed_layout.count())
                       if panel._feed_layout.itemAt(i).widget()]
    Path(os.environ["ATURB_TEST_OUTPUT"]).write_text(json.dumps(result)); app.quit()
def failed():
    result["failure"] = snapshot(); fc.fail_open = True
    panel._port_spin.setValue(int(os.environ["ATURB_TEST_PORT"]))
    panel._on_connect(); poll(finish)
def connected():
    result["success"] = snapshot(); result["history"] = panel._history_toggle.text()
    result["flat"] = [not panel._flat_pattern_bar.isHidden(),
                      panel._export_dxf_btn.isEnabled()]
    panel._port_spin.setValue(int(os.environ["ATURB_TEST_CLOSED_PORT"]))
    panel._on_connect(); poll(failed)
panel._port_spin.setValue(int(os.environ["ATURB_TEST_PORT"])); panel._on_connect()
result["immediate"] = snapshot()
result["modes"] = [panel._mode_combo.itemText(i) for i in range(panel._mode_combo.count())]
poll(connected); QtCore.QTimer.singleShot(15000, app.quit); app.exec_()
"""


@pytest.mark.freecad
def test_real_pyside_connect_success_failure_and_document_error(tmp_path):
    executable = _freecad_python()
    if executable is None:
        pytest.skip("FreeCAD's bundled Python is not configured")
    workspace = _workspace(tmp_path / "workspace")
    output = tmp_path / "result.json"
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    closed_port = sock.getsockname()[1]
    sock.close()
    with _serving(workspace) as server:
        env = os.environ.copy()
        env.update(QT_QPA_PLATFORM="offscreen", ATURB_TEST_REPO=str(REPO_ROOT),
                   ATURB_TEST_PORT=str(server.bound_port),
                   ATURB_TEST_CLOSED_PORT=str(closed_port),
                   ATURB_TEST_CACHE=str(tmp_path / "cache"),
                   ATURB_TEST_OUTPUT=str(output))
        completed = subprocess.run([str(executable), "-c", QT_SCRIPT], env=env,
                                   capture_output=True, text=True, timeout=30)
    assert completed.returncode == 0, completed.stderr
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["immediate"]["status"] == "Connecting..."
    assert result["immediate"]["badge"] == "Workspace"
    assert result["immediate"]["enabled"] is False
    assert result["success"] == {"status": "Connected · dks0001 · r0001",
                                 "badge": "Connected", "enabled": True, "busy": False}
    assert result["history"] == "History (1)"
    assert result["flat"] == [True, True]
    assert "Construct" in result["modes"]
    assert result["failure"]["status"].startswith("Connection failed:")
    assert result["failure"]["badge"] == "Disconnected"
    assert result["failure"]["enabled"] is True
    assert "document open failed" in result["doc_error"]["status"]
    assert result["doc_error"]["badge"] == "Error"
    assert result["doc_error"]["enabled"] is True
    assert result["cards"].count("ErrorCard") == 2
    assert any("Traceback" in message for message in result["errors"])
