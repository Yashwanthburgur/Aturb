"""Document sync and error formatting for the ATURB FreeCAD panel.

This module imports only the Python standard library. FreeCAD is imported
lazily inside the methods that need it, so the module imports and runs in
offline pytest without FreeCAD installed.
"""

from __future__ import annotations

from pathlib import Path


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


class DocumentSync:
    """Open and close FreeCAD documents for the active and candidate revisions."""

    def __init__(self, app=None, cache_dir: Path | None = None) -> None:
        self._app = app
        self._cache_dir = Path(cache_dir) if cache_dir is not None else None
        self._active_doc_name: str | None = None
        self._candidate_doc_name: str | None = None
        self._seq = 0

    def _app_or_import(self):
        if self._app is None:
            import FreeCAD
            self._app = FreeCAD
        return self._app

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

    def open_active(self, fcstd_path: Path) -> str:
        """Open the active revision's document, closing the previous one."""
        app = self._app_or_import()
        if self._active_doc_name and self._active_doc_name in app.listDocuments():
            app.closeDocument(self._active_doc_name)
        doc = app.openDocument(str(fcstd_path))
        self._active_doc_name = doc.Name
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
        return doc.Name

    def close_candidate(self) -> None:
        """Close the candidate document, leaving the active one open."""
        app = self._app_or_import()
        if self._candidate_doc_name and self._candidate_doc_name in app.listDocuments():
            app.closeDocument(self._candidate_doc_name)
        self._candidate_doc_name = None
