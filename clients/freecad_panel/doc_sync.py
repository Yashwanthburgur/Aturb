"""Document sync and error formatting for the ATURB FreeCAD panel.

This module imports only the Python standard library. FreeCAD, FreeCADGui and
PySide are imported lazily inside the methods that need them, so the module
imports and runs in offline pytest without FreeCAD or Qt installed.
"""

from __future__ import annotations

import traceback
from pathlib import Path

FIT_VIEW_DELAY_MS = 100  # starting default


def friendly_error(exc: Exception) -> str:
    """Return a single-line, user-facing message for an exception."""
    status = getattr(exc, "status", None)
    message = getattr(exc, "message", None)
    if isinstance(status, int):
        if status == 0:
            return ("the ATURB server is not running; start it with: "
                    "$env:ATURB_VIEW_PORT = \"8765\"; aturb view <workspace>")
        if status == 409:
            return "The agent is busy with another request"
        if status == 422:
            return message if message else "Request refused by server"
        if status >= 500:
            return "The server could not answer; see its terminal"
        return f"Server error ({status}): {message or ''}".rstrip()
    text = str(exc).replace("\n", " ").replace("\r", " ").strip()
    return text or "An unexpected error occurred"


def log_exception(context: str, exc: Exception) -> None:
    """Log a full traceback to the host console when it is available."""
    details = "".join(traceback.format_exception(
        type(exc), exc, exc.__traceback__))
    try:
        import FreeCAD
        FreeCAD.Console.PrintError(f"{context}: {details}\n")
    except Exception:
        pass


def format_history_row(entry: dict, active_id: str) -> str:
    """Format one history entry as a single line."""
    rev_id = entry.get("id", "?")
    status = entry.get("status", "?")
    instruction = entry.get("instruction", "")
    marker = "* " if rev_id == active_id else "  "
    return f"{marker}{rev_id}  [{status}]  {instruction[:50]}"


def has_active_part(manifest: dict) -> bool:
    """True when the manifest names a verified part."""
    return bool(manifest and manifest.get("status") == "ok" and manifest.get("part_id"))


def _safe_token(value: object) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in str(value))


def _visibility(obj, visible: bool) -> bool:
    try:
        view = getattr(obj, "ViewObject", None)
        if view is None:
            return False
        view.Visibility = visible
        return True
    except Exception:
        return False


def _unfold(obj) -> bool:
    try:
        names = [getattr(obj, key, "") for key in ("Name", "Label", "TypeId")]
        proxy = getattr(obj, "Proxy", None)
        names.append(type(proxy).__name__ if proxy is not None else "")
        return any("unfold" in str(name).lower() for name in names)
    except Exception:
        return False


def _shape_bearing(obj) -> bool:
    if _unfold(obj):
        return False
    type_id = str(getattr(obj, "TypeId", ""))
    if type_id in {
        "Sketcher::SketchObject", "App::Origin", "App::Plane", "App::Line",
        "PartDesign::Plane", "PartDesign::Line", "PartDesign::Point",
    }:
        return False
    try:
        if getattr(obj, "Shape", None) is not None:
            return True
    except Exception:
        pass
    return type_id == "PartDesign::Body" or type_id.startswith(
        ("Part::", "PartDesign::"))


def hide_intermediate_objects(doc) -> None:
    """Show only final shape tips, never sketches, datums or flat patterns."""
    try:
        objects = list(getattr(doc, "Objects", ()) or ())
    except Exception:
        return
    shapes = [obj for obj in objects if _shape_bearing(obj)]
    shape_ids = {id(obj) for obj in shapes}
    tips = []
    for obj in shapes:
        try:
            parents = list(getattr(obj, "InList", ()) or ())
        except Exception:
            parents = []
        if not any(id(parent) in shape_ids for parent in parents):
            tips.append(obj)
    visible = list(tips)
    for obj in tips:
        if str(getattr(obj, "TypeId", "")) == "PartDesign::Body":
            tip = getattr(obj, "Tip", None)
            if tip is not None and id(tip) in shape_ids:
                visible.append(tip)
    visible_ids = {id(obj) for obj in visible}
    for obj in objects:
        if id(obj) not in visible_ids and (_unfold(obj) or id(obj) in shape_ids
                                           or not _shape_bearing(obj)):
            _visibility(obj, False)
    shown = sum(_visibility(obj, True) for obj in visible)
    if not shown:
        for obj in reversed(shapes):
            if _visibility(obj, True):
                break


class DocumentSync:
    """Open and close FreeCAD documents for the active and candidate revisions."""

    def __init__(self, app=None, cache_dir: Path | None = None,
                 gui=None, schedule_fn=None) -> None:
        self._app = app
        self._gui = gui
        self._gui_tried = gui is not None
        self._schedule_fn = schedule_fn
        self._cache_dir = Path(cache_dir) if cache_dir is not None else None
        self._active_doc_name: str | None = None
        self._candidate_doc_name: str | None = None
        self._seq = 0

    def _app_or_import(self):
        if self._app is None:
            import FreeCAD
            self._app = FreeCAD
        return self._app

    def _gui_or_import(self):
        if not self._gui_tried:
            self._gui_tried = True
            try:
                import FreeCADGui
                self._gui = FreeCADGui
            except Exception:
                self._gui = None
        return self._gui

    def _cache_dir_path(self) -> Path:
        if self._cache_dir is None:
            app = self._app_or_import()
            self._cache_dir = Path(app.getUserAppDataDir()) / "aturb_cache"
        return self._cache_dir

    def next_cache_path(self, role: str, revision_id: str) -> Path:
        """Return a fresh cache path for one download."""
        self._seq += 1
        role = _safe_token(role)
        revision_id = _safe_token(revision_id)
        cache = self._cache_dir_path()
        cache.mkdir(parents=True, exist_ok=True)
        return cache / f"{role}_{revision_id}_{self._seq}.FCStd"

    def next_render_cache_path(self, role: str, revision_id: str) -> Path:
        """Return a fresh cache path for one render download.

        The name ends in ``.png`` and carries the counter of the cache, so
        Windows never serves a stale image of an earlier download.
        """
        self._seq += 1
        role = _safe_token(role)
        revision_id = _safe_token(revision_id)
        cache = self._cache_dir_path()
        cache.mkdir(parents=True, exist_ok=True)
        return cache / f"{role}_{revision_id}_{self._seq}.png"

    def open_active(self, fcstd_path: Path) -> str:
        """Open the active revision's document, closing the previous one."""
        app = self._app_or_import()
        if self._active_doc_name and self._active_doc_name in app.listDocuments():
            app.closeDocument(self._active_doc_name)
        doc = app.openDocument(str(fcstd_path))
        self._active_doc_name = doc.Name
        self._show_document(doc)
        return doc.Name

    def open_candidate(self, fcstd_path: Path) -> str:
        """Open the candidate document beside the active one."""
        app = self._app_or_import()
        if self._candidate_doc_name and self._candidate_doc_name in app.listDocuments():
            app.closeDocument(self._candidate_doc_name)
        doc = app.openDocument(str(fcstd_path))
        try:
            doc.Label = f"{doc.Label} (ATURB candidate)"
        except Exception:
            pass
        self._candidate_doc_name = doc.Name
        self._show_document(doc)
        return doc.Name

    def close_candidate(self) -> None:
        """Close the candidate document, leaving the active one open."""
        app = self._app_or_import()
        if self._candidate_doc_name and self._candidate_doc_name in app.listDocuments():
            app.closeDocument(self._candidate_doc_name)
        self._candidate_doc_name = None

    def _show_document(self, doc) -> None:
        app = self._app_or_import()
        if hasattr(app, "setActiveDocument"):
            try:
                app.setActiveDocument(doc.Name)
            except Exception:
                pass
        gui = self._gui_or_import()
        hide_intermediate_objects(doc)
        if gui is None:
            return
        if hasattr(gui, "setActiveDocument"):
            try:
                gui.setActiveDocument(doc.Name)
            except Exception:
                pass
        if hasattr(gui, "updateGui"):
            try:
                gui.updateGui()
            except Exception:
                pass
        self._schedule_fit_view(doc, gui)

    def _schedule_fit_view(self, doc, gui) -> None:
        def _fit_view():
            gdoc = None
            if hasattr(gui, "getDocument"):
                try:
                    gdoc = gui.getDocument(doc.Name)
                except Exception:
                    gdoc = None
            if gdoc is None:
                gdoc = getattr(gui, "ActiveDocument", None)
            view = getattr(gdoc, "ActiveView", None) if gdoc else None
            if view is None:
                return
            if hasattr(view, "viewIsometric"):
                try:
                    view.viewIsometric()
                except Exception:
                    pass
            if hasattr(view, "fitAll"):
                try:
                    view.fitAll()
                except Exception:
                    pass
        if self._schedule_fn is not None:
            self._schedule_fn(_fit_view)
            return
        try:
            from PySide import QtCore
            QtCore.QTimer.singleShot(FIT_VIEW_DELAY_MS, _fit_view)
        except Exception:
            _fit_view()
