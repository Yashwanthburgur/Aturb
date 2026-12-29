"""Action handlers for the ATURB dock panel: plain module-level functions
that take the panel as their first argument.
"""

from __future__ import annotations

import threading
from dataclasses import replace

from PySide import QtCore, QtWidgets

from clients.freecad_panel import cards, view_models
from clients.freecad_panel.api_client import AturbApiError
from clients.freecad_panel.job_runner import (
    cancel_panel_job,
    format_drift_warnings,
    format_grounded_construct_card,
    prepare_prompt_with_selection,
    run_panel_job,
)


def download_sheet(panel, client, revision_id, payload):
    """Download the sheet render of the pending revision, or nothing.

    A missing or failing render is not an error: the card shows without a
    thumbnail and the approval is never blocked.
    """
    if not view_models.has_pending_sheet(payload):
        return None
    try:
        dest = panel._doc_sync.next_render_cache_path(
            "candidate_sheet", revision_id)
        client.download_render("sheet", dest, pending=True)
    except Exception:
        return None
    return dest


def on_send(panel):
    if not panel._send_btn.isEnabled():
        return
    if panel._active_worker is not None:
        return
    text = panel._prompt.toPlainText().strip()
    if not text:
        panel._prompt.setFocus()
        return
    if panel._client is None:
        panel._add_card(cards.ErrorCard("Connect to the ATURB server first."))
        return
    mode = panel._mode_combo.currentText().lower()
    selection_text, selection_count = prepare_prompt_with_selection(mode, text)
    if selection_count > 0:
        panel._selection_chip.setText(
            f"Selection: {selection_count} measured feature(s)")
        panel._selection_chip.setVisible(True)
    else:
        panel._selection_chip.setVisible(False)
    panel._add_card(cards.UserBubbleCard(text))
    panel._prompt.clear()
    label = ("Constructing part via ATURB server..." if mode == "construct"
             else "Editing part via ATURB server..." if mode == "edit"
             else "Generating initial part...")
    panel._start_working(label)
    panel._set_busy(True)
    payload = ({"instruction": selection_text} if mode == "edit"
               else {"requirement": selection_text})

    def on_started(job_id, started):
        QtCore.QTimer.singleShot(0, lambda: panel._set_active_job(job_id))

    def on_progress(model):
        QtCore.QTimer.singleShot(
            0, lambda: panel._job_stage_changed.emit(model.stage))

    def work():
        snapshot = run_panel_job(panel._client, mode, payload,
                                 on_started=on_started,
                                 on_progress=on_progress)
        if snapshot.get("status") != "succeeded":
            return snapshot
        result = snapshot.get("result") or {}
        if mode == "edit":
            if result.get("status") == "pending":
                rev_id = result.get("revision_id", "")
                cand = panel._doc_sync.next_cache_path("candidate", rev_id)
                panel._client.download_pending("native_file", cand)
                result["_candidate_path"] = str(cand)
                sheet = panel._download_sheet(panel._client, rev_id, result)
                result["_sheet_path"] = str(sheet) if sheet else None
        elif mode == "generate":
            if result.get("status") == "ok":
                active = panel._doc_sync.next_cache_path("active", "r0001")
                panel._client.download("native_file", active)
                result["_active_path"] = str(active)
        result["_history"] = panel._client.get_history()
        snapshot["result"] = result
        return snapshot

    def on_ok(snapshot):
        panel._stop_working()
        status = snapshot.get("status")
        if status == "cancelled":
            reason = snapshot.get("error") or "cancelled"
            panel._add_card(cards.ReceiptCard(f"Cancelled — {reason}"))
            panel._set_badge("ready")
            panel._set_busy(False)
            return
        if status == "failed":
            raise AturbApiError(snapshot.get("error_status") or 500,
                                snapshot.get("error") or "job failed")
        result = snapshot.get("result") or {}
        history = result.get("_history") or {}
        if mode == "construct":
            panel._handle_construct_result(result)
        elif mode == "edit":
            panel._handle_edit_result(result, history, text)
            panel._active_revision = str(history.get(
                "active_revision") or panel._active_revision)
            panel._refresh_header()
            panel._set_busy(False)
        else:
            panel._handle_generate_result(result, history, text)
            panel._active_revision = str(history.get(
                "active_revision") or panel._active_revision)
            panel._refresh_header()
            panel._set_busy(False)

    panel._run_async(work, on_ok)


def handle_construct_result(panel, result):
    history = result.get("_history") or {}
    panel._add_card(cards.ConstructResultCard(
        format_grounded_construct_card(result)))
    if result.get("status") == "ok":
        panel._has_part = True
        panel._part_id = str(result.get("part_id") or panel._part_id)
        panel._set_badge("ready")
        try:
            active = panel._doc_sync.next_cache_path("active", "r0001")
            panel._client.download("native_file", active)
            panel._doc_sync.open_active(active)
        except Exception:
            pass
    else:
        panel._set_badge("error")
    panel._refresh_history(history)
    panel._refresh_flat_pattern(panel._client.get_manifest())
    panel._active_revision = str(history.get(
        "active_revision") or panel._active_revision)
    panel._refresh_header()
    panel._set_busy(False)


def handle_edit_result(panel, result, history, text):
    status = result.get("status")
    if status == "pending":
        cand = result.get("_candidate_path")
        if cand:
            panel._doc_sync.open_candidate(cand)
        panel._remove_card(panel._pending_card)
        model = view_models.build_diff_card_model(result)
        drift = format_drift_warnings(result.get("change_report"))
        if drift:
            model = replace(model, warnings=model.warnings + drift)
        panel._pending_card = cards.CadDiffCard(
            model, render_path=result.get("_sheet_path"))
        panel._add_card(panel._pending_card)
        panel._set_pending(result.get("revision_id"), text)
        panel._set_badge("pending")
    elif status == "question":
        panel._add_card(cards.QuestionCard(str(result.get("question") or "")))
        panel._set_badge("question")
        panel._prompt.setFocus()
    elif status == "error":
        detail = result.get("error") or result.get(
            "stop_reason") or "unknown error"
        panel._add_card(cards.ErrorCard(
            f"{result.get('stop_reason', 'error')}: {detail}"))
        panel._set_badge("error")
    else:
        panel._add_card(cards.ReceiptCard(view_models.format_receipt(
            "Edited", str(result.get("revision_id") or ""), text)))
        panel._set_badge("ready")
    panel._refresh_history(history)


def handle_generate_result(panel, result, history, text):
    status = result.get("status")
    if status == "ok":
        active = result.get("_active_path")
        if active:
            panel._doc_sync.open_active(active)
        panel._has_part = True
        panel._part_id = str(result.get("part_id") or panel._part_id)
        panel._add_card(cards.ReceiptCard(
            view_models.format_receipt("Generated", "", text)))
        panel._set_badge("ready")
    else:
        detail = result.get("error") or result.get(
            "stop_reason") or "unknown error"
        panel._add_card(cards.ErrorCard(
            f"{result.get('stop_reason', 'error')}: {detail}"))
        panel._set_badge("error")
    panel._refresh_history(history)


def on_cancel(panel):
    if panel._client is None or not panel._active_job_id:
        return
    panel._cancel_btn.setEnabled(False)
    if panel._working_card is not None:
        panel._working_card.set_stage("Cancelling...")
    job_id = panel._active_job_id

    def work():
        try:
            cancel_panel_job(panel._client, job_id)
        except Exception:
            pass

    thread = threading.Thread(target=work, daemon=True)
    thread.start()


def decide(panel, approve):
    if not panel._pending_id:
        return
    pending_id = panel._pending_id
    instruction = panel._pending_instruction

    def work():
        if approve:
            panel._client.approve(pending_id)
            history = panel._client.get_history()
            active = panel._doc_sync.next_cache_path("active", pending_id)
            panel._client.download("native_file", active)
            return {"history": history, "active_path": str(active)}
        panel._client.reject(pending_id)
        return {"history": panel._client.get_history()}

    def on_ok(result):
        panel._doc_sync.close_candidate()
        if approve:
            panel._doc_sync.open_active(result["active_path"])
        panel._remove_card(panel._pending_card)
        panel._pending_card = None
        action = "Approved" if approve else "Rejected"
        panel._add_card(cards.ReceiptCard(view_models.format_receipt(
            action, pending_id, instruction)))
        panel._refresh_history(result["history"])
        if approve:
            panel._active_revision = pending_id
        panel._set_pending(None)
        panel._set_badge("ready")
        panel._refresh_header()
        panel._set_busy(False)

    panel._run_async(work, on_ok)


def on_rollback(panel):
    item = panel._history.currentItem()
    if item is None:
        panel._add_card(cards.ErrorCard("Select a revision to roll back to."))
        return
    entry = item.data(QtCore.Qt.UserRole)
    if not isinstance(entry, dict) or entry.get("status") != "ok":
        panel._add_card(cards.ErrorCard(
            "Select a verified revision to roll back to."))
        return
    rev_id = str(entry.get("id") or "")
    answer = QtWidgets.QMessageBox.question(
        panel, "Rollback", f"Roll back to {rev_id}?")
    if answer != QtWidgets.QMessageBox.Yes:
        return

    def work():
        panel._client.rollback(rev_id)
        history = panel._client.get_history()
        active = panel._doc_sync.next_cache_path("active", rev_id)
        panel._client.download("native_file", active)
        return {"history": history, "active_path": str(active)}

    def on_ok(result):
        panel._doc_sync.open_active(result["active_path"])
        panel._refresh_history(result["history"])
        panel._active_revision = rev_id
        panel._add_card(cards.ReceiptCard(
            view_models.format_receipt("Rolled back", rev_id)))
        panel._history_toggle.setChecked(False)
        panel._set_badge("ready")
        panel._refresh_header()
        panel._set_busy(False)

    panel._run_async(work, on_ok)
