"""The ATURB dock panel for FreeCAD: a thin PySide dock over loopback HTTP."""

from __future__ import annotations

from PySide import QtCore, QtWidgets

from clients.freecad_panel import panel_actions
from clients.freecad_panel.cards import ErrorCard, WorkingCard
from clients.freecad_panel.connect_flow import (
    apply_connection,
    fail_connection,
    fetch_connection,
)
from clients.freecad_panel.doc_sync import (
    DocumentSync,
    format_history_row,
    friendly_error,
)
from clients.freecad_panel.job_runner import cancel_panel_job
from clients.freecad_panel.job_view_models import format_workspace_subtitle
from clients.freecad_panel.theme import PANEL_QSS, badge_spec
from clients.freecad_panel.trace_card import TracePollController
from clients.freecad_panel.ui_builder import build_panel_ui, export_dxf
from clients.freecad_panel.view_models import flat_pattern_summary
from clients.freecad_panel.worker import CallWorker

DOCK_OBJECT_NAME = "AturbDockPanel"
DEFAULT_PORT = 8765  # starting default
ELAPSED_TICK_MS = 1000  # starting default


class AturbPanel(QtWidgets.QDockWidget):
    """The ATURB dock panel."""

    _job_stage_changed = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__("ATURB", parent)
        self.setObjectName(DOCK_OBJECT_NAME)
        self.setMinimumWidth(330)
        self._client = None
        self._doc_sync = DocumentSync()
        self._active_worker = None
        self._active_job_id = None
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
        self._job_stage_changed.connect(self._on_job_stage_changed)
        self._trace_poll = TracePollController(self, self._trace_card)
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
            text = "Not connected"
        else:
            subtitle = format_workspace_subtitle(
                self._part_id, self._active_revision,
                has_part=self._has_part, empty=not self._has_part)
            text = f"Connected · {subtitle}"
        self._subtitle.setText(text)
        self._connection_status.setText(text)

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
        self._trace_poll.start()

    def _stop_working(self):
        self._set_active_job(None)
        self._trace_poll.stop()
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
        self._spec_card.set_busy(busy)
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
            self._trace_poll.refresh()
        except Exception as exc:
            self._stop_working()
            if on_err is not None:
                on_err(exc)
            else:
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
        return panel_actions.download_sheet(self, client, revision_id, payload)

    def _on_connect(self):
        if self._active_worker is not None:
            return
        self._trace_card.clear()
        port = self._port_spin.value()
        self._subtitle.setText("Connecting...")
        self._connection_status.setText("Connecting...")
        self._set_badge("working")
        self._run_async(
            lambda: fetch_connection(self, port),
            lambda result: self._after_connect(port, result),
            lambda exc: fail_connection(self, exc))

    def _after_connect(self, port, result):
        apply_connection(self, port, result)
        QtCore.QTimer.singleShot(0, self._refresh_spec)

    def _refresh_spec(self):
        if self._client is None:
            return
        self._run_async(lambda: self._client.fetch_spec(),
                        lambda payload: self._spec_card.set_spec(payload))

    def _set_active_job(self, job_id):
        self._active_job_id = job_id
        self._cancel_btn.setVisible(bool(job_id))
        self._cancel_btn.setEnabled(bool(job_id))

    def _on_job_stage_changed(self, stage):
        if self._working_card is not None:
            self._working_card.set_stage(stage)

    def _on_cancel(self):
        return panel_actions.on_cancel(self)

    def _on_send(self):
        return panel_actions.on_send(self)

    def _handle_construct_result(self, result):
        return panel_actions.handle_construct_result(self, result)

    def _handle_edit_result(self, result, history, text):
        return panel_actions.handle_edit_result(self, result, history, text)

    def _handle_generate_result(self, result, history, text):
        return panel_actions.handle_generate_result(
            self, result, history, text)

    def _decide(self, approve):
        return panel_actions.decide(self, approve)

    def _on_approve(self):
        self._decide(True)

    def _on_reject(self):
        self._decide(False)

    def _on_rollback(self):
        return panel_actions.on_rollback(self)

    def closeEvent(self, event):
        self._trace_poll.close()
        self._elapsed_timer.stop()
        if self._active_job_id:
            try:
                cancel_panel_job(self._client, self._active_job_id)
            except Exception:
                pass
        super().closeEvent(event)
