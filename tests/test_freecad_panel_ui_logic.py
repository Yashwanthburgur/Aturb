"""Offline tests for the FreeCAD panel's pure-Python logic."""

from __future__ import annotations

import ast
from pathlib import Path

from clients.freecad_panel.api_client import AturbApiError
from clients.freecad_panel.doc_sync import (
    DocumentSync,
    format_history_row,
    friendly_error,
    has_active_part,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PANEL_DIR = REPO_ROOT / "clients" / "freecad_panel"


class _FakeViewObject:
    def __init__(self):
        self.Visibility = False


class _FakeObj:
    def __init__(self, type_id, in_list=()):
        self.TypeId = type_id
        self.InList = list(in_list)
        self.ViewObject = _FakeViewObject()
        self.Tip: object = None


class _FakeDoc:
    def __init__(self, name, objects):
        self.Name = name
        self.Label = name
        self.Objects = objects


class _FakeApp:
    def __init__(self, tmp_path):
        self._docs = {}
        self._counter = 0
        self._tmp = tmp_path
        self.active_doc = None

    def getUserAppDataDir(self):
        return str(self._tmp)

    def listDocuments(self):
        return list(self._docs)

    def openDocument(self, path):
        self._counter += 1
        name = f"Doc{self._counter}"
        body = _FakeObj("PartDesign::Body")
        tip = _FakeObj("PartDesign::Pad", in_list=[body])
        body.Tip = tip
        sketch = _FakeObj("Sketcher::SketchObject", in_list=[body])
        part = _FakeObj("Part::Feature")
        doc = _FakeDoc(name, [body, tip, sketch, part])
        self._docs[name] = doc
        return doc

    def closeDocument(self, name):
        self._docs.pop(name, None)

    def setActiveDocument(self, name):
        self.active_doc = name


class _FakeView:
    def __init__(self):
        self.isometric_called = False
        self.fit_all_called = False

    def viewIsometric(self):
        self.isometric_called = True

    def fitAll(self):
        self.fit_all_called = True


class _FakeGuiDoc:
    def __init__(self, view):
        self.ActiveView = view


class _FakeGui:
    def __init__(self):
        self.active_doc = None
        self._view = _FakeView()
        self._gdoc: _FakeGuiDoc | None = _FakeGuiDoc(self._view)

    def setActiveDocument(self, name):
        self.active_doc = name

    def getDocument(self, name):
        return self._gdoc

    def updateGui(self):
        pass


def _sync_schedule(fn):
    fn()


def test_friendly_error_status_0():
    exc = AturbApiError(0, "the ATURB server is not running on port 8765")
    msg = friendly_error(exc)
    assert "aturb view" in msg
    assert "ATURB_VIEW_PORT" in msg


def test_friendly_error_status_409():
    assert friendly_error(AturbApiError(409, "busy")
                          ) == "The agent is busy with another request"


def test_friendly_error_status_422():
    assert friendly_error(AturbApiError(422, "refused")) == "refused"
    assert friendly_error(AturbApiError(
        422, "")) == "Request refused by server"


def test_friendly_error_status_500():
    assert friendly_error(AturbApiError(500, "boom")
                          ) == "The server could not answer; see its terminal"


def test_friendly_error_status_404():
    assert "404" in friendly_error(AturbApiError(404, "not found"))


def test_friendly_error_generic_exception():
    msg = friendly_error(ValueError("something went wrong\nwith a traceback"))
    assert "\n" not in msg
    assert "Traceback" not in msg


def test_format_history_row_active_marker():
    entry = {"id": "r0002", "status": "ok", "instruction": "make it bigger"}
    row = format_history_row(entry, "r0002")
    assert row.startswith("* ")
    assert "r0002" in row
    assert "[ok]" in row
    assert "make it bigger" in row


def test_format_history_row_inactive_and_truncated():
    entry = {"id": "r0001", "status": "ok", "instruction": "x" * 100}
    row = format_history_row(entry, "r0002")
    assert row.startswith("  ")
    assert "x" * 50 in row
    assert "x" * 51 not in row


def test_has_active_part():
    assert has_active_part({}) is False
    assert has_active_part({"status": "error", "part_id": "part0001"}) is False
    assert has_active_part({"status": "ok", "part_id": "part0001"}) is True


def test_next_cache_path_generates_distinct_paths(tmp_path):
    app = _FakeApp(tmp_path)
    sync = DocumentSync(app=app, cache_dir=tmp_path / "cache")
    p1 = sync.next_cache_path("active", "r0001")
    p2 = sync.next_cache_path("active", "r0001")
    assert p1 != p2
    assert p1.name.startswith("active_r0001_")
    assert p2.name.startswith("active_r0001_")
    assert p1.suffix == ".FCStd"


def test_open_active_closes_prior_active(tmp_path):
    app = _FakeApp(tmp_path)
    sync = DocumentSync(app=app, cache_dir=tmp_path / "cache")
    p1 = tmp_path / "a.FCStd"
    p1.write_bytes(b"a")
    p2 = tmp_path / "b.FCStd"
    p2.write_bytes(b"b")
    name1 = sync.open_active(p1)
    assert name1 in app.listDocuments()
    name2 = sync.open_active(p2)
    assert name1 not in app.listDocuments()
    assert name2 in app.listDocuments()


def test_open_candidate_opens_beside_active(tmp_path):
    app = _FakeApp(tmp_path)
    sync = DocumentSync(app=app, cache_dir=tmp_path / "cache")
    active = tmp_path / "active.FCStd"
    active.write_bytes(b"a")
    candidate = tmp_path / "candidate.FCStd"
    candidate.write_bytes(b"c")
    active_name = sync.open_active(active)
    cand_name = sync.open_candidate(candidate)
    assert active_name in app.listDocuments()
    assert cand_name in app.listDocuments()
    assert cand_name != active_name


def test_close_candidate_leaves_active_open(tmp_path):
    app = _FakeApp(tmp_path)
    sync = DocumentSync(app=app, cache_dir=tmp_path / "cache")
    active = tmp_path / "active.FCStd"
    active.write_bytes(b"a")
    candidate = tmp_path / "candidate.FCStd"
    candidate.write_bytes(b"c")
    active_name = sync.open_active(active)
    cand_name = sync.open_candidate(candidate)
    sync.close_candidate()
    assert cand_name not in app.listDocuments()
    assert active_name in app.listDocuments()


def test_panel_files_parse():
    for name in ("panel.py", "worker.py", "ATURB.FCMacro"):
        path = PANEL_DIR / name
        ast.parse(path.read_text(encoding="utf-8"))


def test_macro_does_not_use_bare_file():
    text = (PANEL_DIR / "ATURB.FCMacro").read_text(encoding="utf-8")
    assert 'globals().get("__file__")' in text
    assert text.count("__file__") == text.count('globals().get("__file__")')


def test_open_active_activates_and_fits(tmp_path):
    app = _FakeApp(tmp_path)
    gui = _FakeGui()
    sync = DocumentSync(app=app, gui=gui, schedule_fn=_sync_schedule,
                        cache_dir=tmp_path / "cache")
    p = tmp_path / "test.FCStd"
    p.write_bytes(b"fake")
    name = sync.open_active(p)
    assert app.active_doc == name
    assert gui.active_doc == name
    doc = app._docs[name]
    body = next(o for o in doc.Objects if o.TypeId == "PartDesign::Body")
    tip = body.Tip
    sketch = next(o for o in doc.Objects if o.TypeId ==
                  "Sketcher::SketchObject")
    part = next(o for o in doc.Objects if o.TypeId == "Part::Feature")
    assert body.ViewObject.Visibility is True
    assert tip.ViewObject.Visibility is True
    assert sketch.ViewObject.Visibility is False
    assert part.ViewObject.Visibility is True
    assert gui._view.isometric_called
    assert gui._view.fit_all_called


def test_open_candidate_activates_and_fits(tmp_path):
    app = _FakeApp(tmp_path)
    gui = _FakeGui()
    sync = DocumentSync(app=app, gui=gui, schedule_fn=_sync_schedule,
                        cache_dir=tmp_path / "cache")
    active = tmp_path / "active.FCStd"
    active.write_bytes(b"a")
    candidate = tmp_path / "candidate.FCStd"
    candidate.write_bytes(b"c")
    sync.open_active(active)
    name = sync.open_candidate(candidate)
    assert app.active_doc == name
    assert gui.active_doc == name
    assert gui._view.isometric_called
    assert gui._view.fit_all_called


def test_fit_view_no_active_view(tmp_path):
    app = _FakeApp(tmp_path)
    gui = _FakeGui()
    gui._gdoc = None
    sync = DocumentSync(app=app, gui=gui, schedule_fn=_sync_schedule,
                        cache_dir=tmp_path / "cache")
    p = tmp_path / "test.FCStd"
    p.write_bytes(b"fake")
    sync.open_active(p)


def test_has_active_part_real_manifest_shape():
    seeded = {
        "status": "ok", "part_id": "plt0001", "stop_reason": "built",
        "attempts": 1, "input_tokens": 100, "output_tokens": 50,
        "cost_usd": 0.0, "prompt_version": "abc123", "build_status": "ok",
        "failure_kind": "", "error": "", "conventions": [],
        "part_file": "project/parts/plt0001_candidate.py",
        "step_file": "project/out/plt0001/plt0001.step",
        "native_file": "project/out/plt0001/plt0001.FCStd",
        "is_valid": True, "is_single_solid": True,
        "volume": 1000.0, "bbox_size": [10.0, 10.0, 10.0],
        "hole_count": 0, "holes": [],
        "engineering": {}, "assembly": {},
    }
    assert has_active_part(seeded) is True
    assert has_active_part({}) is False
    assert has_active_part({"status": "error", "part_id": "plt0001"}) is False
    assert has_active_part({"status": "ok"}) is False
