"""The ATURB dock panel for FreeCAD: a thin PySide dock over loopback HTTP."""

from __future__ import annotations

from PySide import QtCore, QtWidgets

from clients.freecad_panel.api_client import AturbClient
from clients.freecad_panel.cards import (
    CadDiffCard,
    ConstructResultCard,
    ErrorCard,
    QuestionCard,
    ReceiptCard,
    UserBubbleCard,
    WorkingCard,
)
from clients.freecad_panel.doc_sync import (
    DocumentSync,
    format_history_row,
    friendly_error,
    has_active_part,
)
from clients.freecad_panel.theme import PANEL_QSS, badge_spec
from clients.freecad_panel.ui_builder import build_panel_ui, export_dxf
from clients.freecad_panel.view_models import (
    build_diff_card_model,
    build_pending_resume_model,
    build_workspace_context,
    construct_result_card,
    flat_pattern_summary,
    format_receipt,
    has_pending_sheet,
)
from clients.freecad_panel.worker import CallWorker

DOCK_OBJECT_NAME = "AturbDockPanel"
DEFAULT_PORT = 8765  # starting default
ELAPSED_TICK_MS = 1000  # starting default


class AturbPanel(QtWidgets.QDockWidget):
    """The ATURB dock panel."""
    def __init__(self, parent=None):
        super().__init__("ATURB", parent)
        self.setObjectName(DOCK_OBJECT_NAME)
        self.setMinimumWidth(330)
        self._client = None
        self._doc_sync = DocumentSync()
        self._active_worker = None
        self._pending_id = None
        self._pending_instruction = ""
        self._working_card = None
        self._pending_card = None
        self._welcome_card = None
        self._part_id = ""
        self._active_revision = ""
        self._has_part = False
        self._elapsed_seconds = 0
        self._elapsed_timer = QtCore.QTimer(self)
        self._elapsed_timer.setInterval(ELAPSED_TICK_MS)
        self._elapsed_timer.timeout.connect(self._on_elapsed_tick)
        build_panel_ui(self, DEFAULT_PORT)
        self.setStyleSheet(PANEL_QSS)
    def _set_badge(self, state):
        label, variant = badge_spec(state)
        self._status_pill.setText(label)
        self._status_pill.setProperty("state", variant)
        style = self._status_pill.style()
        style.unpolish(self._status_pill)
        style.polish(self._status_pill)
    def _refresh_header(self):
        if self._client is None:
            self._subtitle.setText("Not connected")
        elif self._part_id:
            self._subtitle.setText(
                f"{self._part_id} · {self._active_revision or 'no revision'}")
        else:
            self._subtitle.setText("Empty workspace")
    def _refresh_history(self, history):
        self._history.clear()
        active = history.get("active_revision") or ""
        revisions = history.get("revisions")
        if not isinstance(revisions, list):
            revisions = []
        for entry in revisions:
            if not isinstance(entry, dict):
                continue
            item = QtWidgets.QListWidgetItem(format_history_row(entry, active))
            item.setData(QtCore.Qt.UserRole, entry)
            self._history.addItem(item)
        self._history_toggle.setText(f"History ({len(revisions)})")
    def _add_card(self, card):
        if self._welcome_card is not None:
            self._welcome_card.hide()
            self._welcome_card = None
        self._feed_layout.insertWidget(self._feed_layout.count() - 1, card)
        QtCore.QTimer.singleShot(0, self._scroll_to_bottom)
    def _remove_card(self, card):
        if card is None:
            return
        self._feed_layout.removeWidget(card)
        card.setParent(None)
        card.deleteLater()
    def _scroll_to_bottom(self):
        try:
            bar = self._feed_scroll.verticalScrollBar()
            if bar is not None:
                bar.setValue(bar.maximum())
        except RuntimeError:
            pass
    def _start_working(self, label):
        self._stop_working()
        self._elapsed_seconds = 0
        self._working_card = WorkingCard(label)
        self._add_card(self._working_card)
        self._elapsed_timer.start()
    def _stop_working(self):
        self._elapsed_timer.stop()
        self._remove_card(self._working_card)
        self._working_card = None
    def _on_elapsed_tick(self):
        self._elapsed_seconds += 1
        if self._working_card is not None:
            self._working_card.set_elapsed(self._elapsed_seconds)
    def _refresh_flat_pattern(self, manifest):
        summary = flat_pattern_summary(manifest)
        if summary is None:
            self._flat_pattern_bar.setVisible(False)
            return
        self._flat_pattern_label.setText("\n".join(summary.lines))
        self._export_dxf_btn.setEnabled(summary.can_download_dxf)
        self._flat_pattern_bar.setVisible(True)
    def _on_export_dxf(self):
        export_dxf(self)
    def _set_pending(self, pending_id, instruction=""):
        self._pending_id = pending_id
        self._pending_instruction = instruction
        self._review_bar.setVisible(pending_id is not None)
        self._set_busy(False)
    def _set_busy(self, busy):
        self._connect_btn.setEnabled(not busy)
        self._port_spin.setEnabled(not busy)
        self._port_toggle.setEnabled(not busy)
        self._history_toggle.setEnabled(not busy)
        self._rollback_btn.setEnabled(not busy)
        self._prompt.setEnabled(not busy)
        self._send_btn.setEnabled(
            not busy and self._client is not None and self._pending_id is None)
        self._approve_btn.setEnabled(not busy and self._pending_id is not None)
        self._reject_btn.setEnabled(not busy and self._pending_id is not None)
    def _on_port_toggle(self, checked):
        self._connect_drawer.setVisible(checked)
    def _on_history_toggle(self, checked):
        self._history_drawer.setVisible(checked)
    def _run_async(self, fn, on_ok, on_err=None):
        if self._active_worker is not None:
            return
        self._set_busy(True)
        worker = CallWorker(fn, parent=self)
        self._active_worker = worker
        worker.succeeded.connect(
            lambda r: self._on_worker_ok(r, on_ok, on_err))
        worker.failed.connect(lambda e: self._on_worker_err(e, on_err))
        worker.finished.connect(self._on_worker_finished)
        worker.start()
    def _on_worker_ok(self, result, on_ok, on_err):
        try:
            on_ok(result)
        except Exception as exc:
            self._stop_working()
            self._add_card(ErrorCard(friendly_error(exc)))
            self._set_badge("error")
            self._set_busy(False)
    def _on_worker_err(self, exc, on_err):
        self._stop_working()
        if on_err is not None:
            on_err(exc)
            return
        status = getattr(exc, "status", None)
        self._add_card(ErrorCard(friendly_error(exc)))
        self._set_badge("disconnected" if status == 0 else "error")
        self._set_busy(False)
    def _on_worker_finished(self):
        worker = self._active_worker
        self._active_worker = None
        if worker is not None:
            worker.deleteLater()
        self._set_busy(False)
    def _download_sheet(self, client, revision_id, payload):
        """Download the sheet render of the pending revision, or nothing.

        The call runs inside the worker closure, never on the GUI thread. A
        render that is missing or that fails is not an error: the card is
        shown without a thumbnail and the approval is never blocked.
        """
        if not has_pending_sheet(payload):
            return None
        try:
            dest = self._doc_sync.next_render_cache_path(
                "candidate_sheet", revision_id)
            client.download_render("sheet", dest, pending=True)
        except Exception:
            return None
        return dest
    def _on_connect(self):
        port = self._port_spin.value()
        self._set_badge("working")

        def work():
            client = AturbClient(port)
            manifest = client.get_manifest()
            history = client.get_history()
            active_id = history.get("active_revision") or ""
            active_path = candidate_path = None
            if has_active_part(manifest):
                active_path = self._doc_sync.next_cache_path(
                    "active", active_id or "active")
                client.download("native_file", active_path)
            pending = history.get("pending_revision")
            sheet_path = None
            if pending:
                candidate_path = self._doc_sync.next_cache_path(
                    "candidate", pending)
                client.download_pending("native_file", candidate_path)
                sheet_path = self._download_sheet(client, pending, history)
            return {"manifest": manifest, "history": history,
                    "active_path": active_path, "candidate_path": candidate_path,
                    "pending_id": pending, "sheet_path": sheet_path}

        def on_ok(result):
            self._client = AturbClient(port)
            if result["active_path"]:
                self._doc_sync.open_active(result["active_path"])
            if result["candidate_path"]:
                self._doc_sync.open_candidate(result["candidate_path"])
            manifest = result["manifest"]
            history = result["history"]
            context = build_workspace_context(manifest, history)
            self._part_id = context.part_id
            self._active_revision = context.active_revision
            self._has_part = context.has_part
            self._refresh_header()
            self._refresh_history(history)
            self._port_toggle.setChecked(False)
            pending = result["pending_id"]
            if pending:
                instruction = next(
                    (str(e.get("instruction") or "") for e in
                     history.get("revisions") or []
                     if isinstance(e, dict) and e.get("id") == pending), "")
                self._remove_card(self._pending_card)
                self._pending_card = CadDiffCard(build_pending_resume_model(history),
                                                 render_path=result["sheet_path"])
                self._add_card(self._pending_card)
                self._set_pending(pending, instruction)
                self._set_badge("pending")
            else:
                self._set_badge("ready")
                self._refresh_flat_pattern(manifest)
                self._set_busy(False)

            self._run_async(work, on_ok)
    def _on_send(self):
        if not self._send_btn.isEnabled():
            return
        if self._active_worker is not None:
            return
        text = self._prompt.toPlainText().strip()
        if not text:
            self._prompt.setFocus()
            return
        if self._client is None:
            self._add_card(ErrorCard("Connect to the ATURB server first."))
            return
        mode = self._mode_combo.currentText().lower()
        self._add_card(UserBubbleCard(text))
        self._prompt.clear()
        if mode == "construct":
            self._start_working("Constructing part via ATURB server...")
            self._set_busy(True)

            def work():
                result = self._client.construct_part(text)
                result["_history"] = self._client.get_history()
                return {"kind": "construct", "result": result}

            def on_ok(payload):
                self._stop_working()
                result = payload["result"]
                history = result.get("_history") or {}
                self._add_card(ConstructResultCard(
                    construct_result_card(result)))
                if result.get("status") == "ok":
                    self._has_part = True
                    self._part_id = str(result.get("part_id") or self._part_id)
                    self._set_badge("ready")
                    try:
                        active = self._doc_sync.next_cache_path(
                            "active", "r0001")
                        self._client.download("native_file", active)
                        self._doc_sync.open_active(active)
                    except Exception:
                        pass
                else:
                    self._set_badge("error")
                self._refresh_history(history)
                self._refresh_flat_pattern(self._client.get_manifest())
                self._active_revision = str(history.get(
                    "active_revision") or self._active_revision)
                self._refresh_header()
                self._set_busy(False)
            self._run_async(work, on_ok)
            return
        label = ("Editing part via ATURB server..." if self._has_part
                 else "Generating initial part...")
        self._start_working(label)
        self._set_busy(True)

        def work():
            manifest = self._client.get_manifest()
            if has_active_part(manifest):
                result = self._client.edit(text)
                if result.get("status") == "pending":
                    rev_id = result.get("revision_id", "")
                    cand = self._doc_sync.next_cache_path("candidate", rev_id)
                    self._client.download_pending("native_file", cand)
                    result["_candidate_path"] = str(cand)
                    sheet = self._download_sheet(self._client, rev_id, result)
                    result["_sheet_path"] = str(sheet) if sheet else None
                result["_history"] = self._client.get_history()
                return {"kind": "edit", "result": result}
            result = self._client.generate(text)
            if result.get("status") == "ok":
                active = self._doc_sync.next_cache_path("active", "r0001")
                self._client.download("native_file", active)
                result["_active_path"] = str(active)
            result["_history"] = self._client.get_history()
            return {"kind": "generate", "result": result}

        def on_ok(payload):
            self._stop_working()
            result = payload["result"]
            history = result.get("_history") or {}
            if payload["kind"] == "edit":
                self._handle_edit_result(result, history, text)
            else:
                self._handle_generate_result(result, history, text)
            self._active_revision = str(history.get(
                "active_revision") or self._active_revision)
            self._refresh_header()
            self._set_busy(False)

        self._run_async(work, on_ok)
    def _handle_edit_result(self, result, history, text):
        status = result.get("status")
        if status == "pending":
            cand = result.get("_candidate_path")
            if cand:
                self._doc_sync.open_candidate(cand)
            self._remove_card(self._pending_card)
            self._pending_card = CadDiffCard(build_diff_card_model(result),
                                             render_path=result.get("_sheet_path"))
            self._add_card(self._pending_card)
            self._set_pending(result.get("revision_id"), text)
            self._set_badge("pending")
        elif status == "question":
            self._add_card(QuestionCard(str(result.get("question") or "")))
            self._set_badge("question")
            self._prompt.setFocus()
        elif status == "error":
            detail = result.get("error") or result.get(
                "stop_reason") or "unknown error"
            self._add_card(
                ErrorCard(f"{result.get('stop_reason', 'error')}: {detail}"))
            self._set_badge("error")
        else:
            self._add_card(ReceiptCard(format_receipt(
                "Edited", str(result.get("revision_id") or ""), text)))
            self._set_badge("ready")
        self._refresh_history(history)
    def _handle_generate_result(self, result, history, text):
        status = result.get("status")
        if status == "ok":
            active = result.get("_active_path")
            if active:
                self._doc_sync.open_active(active)
            self._has_part = True
            self._part_id = str(result.get("part_id") or self._part_id)
            self._add_card(ReceiptCard(format_receipt("Generated", "", text)))
            self._set_badge("ready")
        else:
            detail = result.get("error") or result.get(
                "stop_reason") or "unknown error"
            self._add_card(
                ErrorCard(f"{result.get('stop_reason', 'error')}: {detail}"))
            self._set_badge("error")
        self._refresh_history(history)
    def _decide(self, approve):
        if not self._pending_id:
            return
        pending_id = self._pending_id
        instruction = self._pending_instruction

        def work():
            if approve:
                self._client.approve(pending_id)
                history = self._client.get_history()
                active = self._doc_sync.next_cache_path("active", pending_id)
                self._client.download("native_file", active)
                return {"history": history, "active_path": str(active)}
            self._client.reject(pending_id)
            return {"history": self._client.get_history()}

        def on_ok(result):
            self._doc_sync.close_candidate()
            if approve:
                self._doc_sync.open_active(result["active_path"])
            self._remove_card(self._pending_card)
            self._pending_card = None
            action = "Approved" if approve else "Rejected"
            self._add_card(ReceiptCard(format_receipt(
                action, pending_id, instruction)))
            self._refresh_history(result["history"])
            if approve:
                self._active_revision = pending_id
            self._set_pending(None)
            self._set_badge("ready")
            self._refresh_header()
            self._set_busy(False)

        self._run_async(work, on_ok)
    def _on_approve(self):
        self._decide(True)
    def _on_reject(self):
        self._decide(False)
    def _on_rollback(self):
        item = self._history.currentItem()
        if item is None:
            self._add_card(ErrorCard("Select a revision to roll back to."))
            return
        entry = item.data(QtCore.Qt.UserRole)
        if not isinstance(entry, dict) or entry.get("status") != "ok":
            self._add_card(
                ErrorCard("Select a verified revision to roll back to."))
            return
        rev_id = str(entry.get("id") or "")
        answer = QtWidgets.QMessageBox.question(
            self, "Rollback", f"Roll back to {rev_id}?")
        if answer != QtWidgets.QMessageBox.Yes:
            return

        def work():
            self._client.rollback(rev_id)
            history = self._client.get_history()
            active = self._doc_sync.next_cache_path("active", rev_id)
            self._client.download("native_file", active)
            return {"history": history, "active_path": str(active)}

        def on_ok(result):
            self._doc_sync.open_active(result["active_path"])
            self._refresh_history(result["history"])
            self._active_revision = rev_id
            self._add_card(ReceiptCard(format_receipt("Rolled back", rev_id)))
            self._history_toggle.setChecked(False)
            self._set_badge("ready")
            self._refresh_header()
            self._set_busy(False)

        self._run_async(work, on_ok)
    def closeEvent(self, event):
        self._elapsed_timer.stop()
        super().closeEvent(event)
