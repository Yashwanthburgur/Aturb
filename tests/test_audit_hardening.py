"""Regression tests for the v0.1.0 hardening of the audit findings.

Each test pins one fix: the precheck sandbox bypass (P1-1), the atomic
managed-workspace swap with rollback (P1-2), lock-safe GET reads during a
swap (P2-1) and the sheet-metal bend validation (P2-2). No test leaves the
machine and the sheet-metal validation tests use a mocked shape, so they run
without a CAD install.
"""

from __future__ import annotations

import http.client
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from clients.viewer.server import create_server
from clients.viewer.workspace import load_workspace
from clients.viewer.workspace_swap import replace_managed_entries
from packs.freecad import sheetmetal as sm
from packs.freecad.precheck import precheck

MANAGED_FILES = ("result.toml", "history.toml")
MANAGED_DIRS = ("revisions", "project")


# --- P1-1: the precheck no longer leaks through __builtins__ --------------- #

BYPASS_SOURCES = [
    '__builtins__.eval("1")',
    '__builtins__["exec"]("x=1")',
    "b = __builtins__",
    'getattr(__builtins__, "eval")("1")',
    'obj.eval("1")',
]

LEGITIMATE_SOURCES = [
    "import FreeCAD as App\nimport Part\nfrom Part import LineSegment\n",
    "import sheetmetal\n\n\ndef build(doc):\n    return doc.Tip\n",
    "import math\n\n\ndef build(doc):\n"
    "    body = doc.addObject('PartDesign::Body', 'Body')\n"
    "    return body\n",
]


@pytest.mark.parametrize("source", BYPASS_SOURCES)
def test_precheck_rejects_the_builtins_bypass(source):
    """Every __builtins__ escape is refused before the CAD is launched."""
    verdict, reasons = precheck(source)
    assert verdict == "rejected_unsafe"
    assert reasons


@pytest.mark.parametrize("source", LEGITIMATE_SOURCES)
def test_precheck_still_accepts_legitimate_part_scripts(source):
    """Ordinary part scripts keep passing the hardened check."""
    assert precheck(source) == ("ok", [])


# --- P1-2: the managed swap is atomic and rolls back ------------------------ #

def _seed_workspace(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "result.toml").write_text("old result", encoding="utf-8")
    (root / "history.toml").write_text("old history", encoding="utf-8")
    (root / "revisions").mkdir()
    (root / "revisions" / "r1.toml").write_text("rev1", encoding="utf-8")
    (root / "project").mkdir()
    (root / "project" / "part.py").write_text("old part", encoding="utf-8")


def _seed_staging(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "result.toml").write_text("new result", encoding="utf-8")
    (root / "history.toml").write_text("new history", encoding="utf-8")
    (root / "revisions").mkdir()
    (root / "revisions" / "r2.toml").write_text("rev2", encoding="utf-8")
    (root / "project").mkdir()
    (root / "project" / "part.py").write_text("new part", encoding="utf-8")


def _residue(tmp_path: Path) -> list[str]:
    return [p.name for p in tmp_path.iterdir()
            if p.name.startswith(".aturb-incoming-")
            or p.name.startswith(".aturb-backup-")]


def test_replace_managed_entries_swaps_cleanly(tmp_path):
    """A successful swap places every staged entry and leaves no residue."""
    workspace = tmp_path / "workspace"
    staged = tmp_path / "staging"
    _seed_workspace(workspace)
    _seed_staging(staged)
    replace_managed_entries(workspace, staged, MANAGED_FILES, MANAGED_DIRS)
    assert (workspace / "result.toml").read_text() == "new result"
    assert (workspace / "history.toml").read_text() == "new history"
    assert (workspace / "revisions" / "r2.toml").read_text() == "rev2"
    assert not (workspace / "revisions" / "r1.toml").exists()
    assert (workspace / "project" / "part.py").read_text() == "new part"
    assert _residue(tmp_path) == []


def test_replace_managed_entries_rolls_back_on_failure(tmp_path, monkeypatch):
    """A mid-swap failure restores every original entry and leaves no residue."""
    workspace = tmp_path / "workspace"
    staged = tmp_path / "staging"
    _seed_workspace(workspace)
    _seed_staging(staged)
    real_replace = os.replace
    state = {"placed": 0, "failed": False}

    def flaky_replace(source, target):
        if not state["failed"] and Path(target).parent == workspace:
            state["placed"] += 1
            if state["placed"] == 2:
                state["failed"] = True
                raise OSError("simulated mid-swap failure")
        return real_replace(source, target)

    monkeypatch.setattr(os, "replace", flaky_replace)
    with pytest.raises(OSError):
        replace_managed_entries(workspace, staged, MANAGED_FILES, MANAGED_DIRS)
    assert (workspace / "result.toml").read_text() == "old result"
    assert (workspace / "history.toml").read_text() == "old history"
    assert (workspace / "revisions" / "r1.toml").read_text() == "rev1"
    assert not (workspace / "revisions" / "r2.toml").exists()
    assert (workspace / "project" / "part.py").read_text() == "old part"
    assert _residue(tmp_path) == []


# --- P2-1: GET reads never see a half-swapped workspace --------------------- #

def _workspace_with_dxf(root: Path, part_id: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "flat.dxf").write_text("0\nEOF\n", encoding="utf-8")
    (root / "result.toml").write_text(
        f'status = "ok"\npart_id = "{part_id}"\nstop_reason = "built"\n'
        '[flat_pattern]\nstatus = "ok"\ndxf = "flat.dxf"\n',
        encoding="utf-8")
    return root


def test_get_reads_are_safe_during_a_workspace_swap(tmp_path):
    """Concurrent reads stay 200 while the active workspace is swapped."""
    ws_a = _workspace_with_dxf(tmp_path / "a", "part0001")
    ws_b = _workspace_with_dxf(tmp_path / "b", "part0002")
    server = create_server(load_workspace(ws_a), port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    threading.Event().wait(0.1)
    stop = threading.Event()
    errors: list[tuple[str, object]] = []
    port = server.bound_port

    def read(path: str) -> None:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            status = response.status
            response.read()
            if status >= 500:
                errors.append((path, status))
        except Exception as exc:  # a crash is the failure this test guards
            errors.append((path, repr(exc)))
        finally:
            connection.close()

    def reader() -> None:
        while not stop.is_set():
            read("/api/manifest")
            read("/api/flat-pattern/dxf")

    def swapper() -> None:
        workspaces = [load_workspace(ws_a), load_workspace(ws_b)]
        index = 0
        while not stop.is_set():
            server.set_workspace(workspaces[index % 2])
            index += 1

    readers = [threading.Thread(target=reader) for _ in range(3)]
    swap = threading.Thread(target=swapper)
    try:
        for worker in readers:
            worker.start()
        swap.start()
        threading.Event().wait(0.4)
    finally:
        stop.set()
        for worker in readers:
            worker.join(timeout=5)
        swap.join(timeout=5)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert errors == []


# --- P2-2: the bend validation sees the real values ------------------------- #

@pytest.mark.parametrize("override", [
    {"thickness_mm": 0.0}, {"thickness_mm": -2.0},
    {"bend_radius_mm": 0.0}, {"angle_deg": 0.0}, {"angle_deg": 180.0},
    {"k_factor": 0.0}, {"k_factor": 1.0}, {"k_factor": 1.5},
])
def test_validate_bend_params_rejects_real_bad_inputs(override):
    """Bad thickness, radius, angle or K-factor are refused without a length."""
    params = dict(thickness_mm=2.0, bend_radius_mm=2.0, angle_deg=90.0,
                  k_factor=0.4)
    params.update(override)
    with pytest.raises(ValueError):
        sm.validate_bend_params(**params)


def test_analytical_bend_allowance_rejects_bad_arguments():
    """The allowance validates the real thickness and K-factor, not a radius."""
    with pytest.raises(ValueError):
        sm.analytical_bend_allowance(90.0, 2.0, 0.0, 0.4)
    with pytest.raises(ValueError):
        sm.analytical_bend_allowance(90.0, 2.0, 2.0, 1.5)


def _mock_plate():
    """Return a stand-in base object whose bounding box gives the thickness."""
    return SimpleNamespace(Shape=SimpleNamespace(
        BoundBox=SimpleNamespace(XLength=120.0, YLength=60.0, ZLength=5.0)))


def test_add_flange_validates_the_real_thickness(monkeypatch):
    """add_flange validates the real sheet thickness and rejects a bad radius."""
    monkeypatch.setattr(sm, "is_sheetmetal_available", lambda: True)
    with pytest.raises(ValueError):
        sm.add_flange(None, _mock_plate(), "Edge3", 20.0, radius_mm=-1.0)


def test_unfold_part_validates_the_real_k_factor(monkeypatch):
    """unfold_part validates the real thickness and rejects a bad K-factor."""
    monkeypatch.setattr(sm, "is_sheetmetal_available", lambda: True)
    with pytest.raises(ValueError):
        sm.unfold_part(None, _mock_plate(), k_factor=1.5)
