"""Connection workflow for the ATURB panel.

HTTP and downloads run on the panel worker. Applying or failing a connection
runs on the Qt main thread through the panel's worker signals.
"""

from __future__ import annotations

from clients.freecad_panel.api_client import AturbClient
from clients.freecad_panel.doc_sync import (
    friendly_error,
    has_active_part,
    log_exception,
)
from clients.freecad_panel.view_models import (
    build_pending_resume_model,
    build_workspace_context,
)


def fetch_connection(panel, port: int) -> dict:
    """Fetch connection state and artifacts without touching Qt widgets."""
    client = AturbClient(port)
    manifest = client.get_manifest()
    history = client.get_history()
    active_id = history.get("active_revision") or ""
    active_path = candidate_path = None
    if has_active_part(manifest):
        active_path = panel._doc_sync.next_cache_path(
            "active", active_id or "active")
        client.download("native_file", active_path)
    pending = history.get("pending_revision")
    sheet_path = None
    if pending:
        candidate_path = panel._doc_sync.next_cache_path("candidate", pending)
        client.download_pending("native_file", candidate_path)
        sheet_path = panel._download_sheet(client, pending, history)
    return {
        "manifest": manifest,
        "history": history,
        "active_path": active_path,
        "candidate_path": candidate_path,
        "pending_id": pending,
        "sheet_path": sheet_path,
    }


def apply_connection(panel, port: int, result: dict) -> None:
    """Apply a fetched connection on the Qt main thread."""
    from clients.freecad_panel.cards import CadDiffCard

    panel._client = AturbClient(port)
    if result["active_path"]:
        panel._doc_sync.open_active(result["active_path"])
    if result["candidate_path"]:
        panel._doc_sync.open_candidate(result["candidate_path"])
    manifest = result["manifest"]
    history = result["history"]
    context = build_workspace_context(manifest, history)
    panel._part_id = context.part_id
    panel._active_revision = context.active_revision
    panel._has_part = context.has_part
    panel._refresh_header()
    panel._refresh_history(history)
    panel._port_toggle.setChecked(False)
    pending = result["pending_id"]
    if pending:
        instruction = next(
            (str(entry.get("instruction") or "") for entry in
             history.get("revisions") or []
             if isinstance(entry, dict) and entry.get("id") == pending), "")
        panel._remove_card(panel._pending_card)
        panel._pending_card = CadDiffCard(
            build_pending_resume_model(history), render_path=result["sheet_path"])
        panel._add_card(panel._pending_card)
        panel._set_pending(pending, instruction)
        panel._set_badge("pending")
    else:
        panel._set_badge("ready")
        panel._refresh_flat_pattern(manifest)
        panel._set_busy(False)


def fail_connection(panel, exc: Exception) -> None:
    """Show a retryable connection failure on the Qt main thread."""
    from clients.freecad_panel.cards import ErrorCard

    log_exception("ATURB Connect", exc)
    panel._client = None
    panel._refresh_header()
    message = friendly_error(exc)
    panel._connection_status.setText(f"Connection failed: {message}")
    panel._add_card(ErrorCard(message))
    status = getattr(exc, "status", None)
    panel._set_badge("disconnected" if status == 0 else "error")
    panel._set_busy(False)
