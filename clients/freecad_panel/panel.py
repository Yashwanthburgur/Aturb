"""The ATURB dock panel for FreeCAD.

A thin PySide dock widget that talks to the ATURB viewer server over loopback
HTTP. It imports nothing from ``aturb/`` or ``clients/viewer/``.
"""

from __future__ import annotations

from PySide import QtCore, QtGui, QtWidgets

from clients.freecad_panel.api_client import AturbClient
from clients.freecad_panel.doc_sync import (
    DocumentSync,
    format_history_row,
    friendly_error,
    has_active_part,
)
from clients.freecad_panel.worker import CallWorker

DOCK_OBJECT_NAME = "AturbDockPanel"
DEFAULT_PORT = 8765  # starting default


class AturbPanel(QtWidgets.QDockWidget):
    """The ATURB dock panel."""

    def __init__(self, parent=None):
        super().__init__("ATURB", parent)
        self.setObjectName(DOCK_OBJECT_NAME)
        self._client = None
        self._doc_sync = DocumentSync()
        self._active_worker = None
        self._pending_id = None
        self._build_ui()

    def _build_ui(self):
        widget = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(widget)
        conn = QtWidgets.QHBoxLayout()
        conn.addWidget(QtWidgets.QLabel("Port"))
        self._port_spin = QtWidgets.QSpinBox()
        self._port_spin.setRange(1, 65535)
        self._port_spin.setValue(DEFAULT_PORT)
        conn.addWidget(self._port_spin)
        self._connect_btn = QtWidgets.QPushButton("Connect")
        self._connect_btn.clicked.connect(self._on_connect)
        conn.addWidget(self._connect_btn)
        self._conn_status = QtWidgets.QLabel("not connected")
        conn.addWidget(self._conn_status)
        layout.addLayout(conn)
        notice = QtWidgets.QLabel(
            "The model opened from ATURB is rebuilt from code on every change. "
            "Edits made by hand in FreeCAD are not kept.")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        self._instruction = QtWidgets.QPlainTextEdit()
        self._instruction.setPlaceholderText(
            "Describe the change or the part to build...")
        layout.addWidget(self._instruction)
        self._send_btn = QtWidgets.QPushButton("Send")
        self._send_btn.clicked.connect(self._on_send)
        layout.addWidget(self._send_btn)
        self._status = QtWidgets.QLabel("")
        layout.addWidget(self._status)
        self._report = QtWidgets.QPlainTextEdit()
        self._report.setReadOnly(True)
        self._report.setFont(QtGui.QFont("Consolas", 9))
        layout.addWidget(self._report)
        review = QtWidgets.QHBoxLayout()
        self._approve_btn = QtWidgets.QPushButton("Approve")
        self._approve_btn.clicked.connect(self._on_approve)
        self._approve_btn.setEnabled(False)
        review.addWidget(self._approve_btn)
        self._reject_btn = QtWidgets.QPushButton("Reject")
        self._reject_btn.clicked.connect(self._on_reject)
        self._reject_btn.setEnabled(False)
        review.addWidget(self._reject_btn)
        layout.addLayout(review)
        self._history = QtWidgets.QListWidget()
        layout.addWidget(self._history)
        self._rollback_btn = QtWidgets.QPushButton("Rollback")
        self._rollback_btn.clicked.connect(self._on_rollback)
        layout.addWidget(self._rollback_btn)
        self.setWidget(widget)

    def _set_busy(self, busy):
        self._connect_btn.setEnabled(not busy)
        self._send_btn.setEnabled(not busy and self._pending_id is None)
        self._instruction.setEnabled(not busy)
        self._approve_btn.setEnabled(not busy and self._pending_id is not None)
        self._reject_btn.setEnabled(not busy and self._pending_id is not None)
        self._rollback_btn.setEnabled(not busy)

    def _sync_buttons(self):
        self._set_busy(False)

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
            self._show_error(exc)

    def _on_worker_err(self, exc, on_err):
        if on_err is not None:
            on_err(exc)
        else:
            self._show_error(exc)

    def _on_worker_finished(self):
        worker = self._active_worker
        self._active_worker = None
        if worker is not None:
            worker.deleteLater()
        self._sync_buttons()

    def _show_error(self, exc):
        message = friendly_error(exc)
        self._status.setText(message)
        self._report.setPlainText(message)

    def _set_pending(self, pending_id):
        self._pending_id = pending_id
        self._approve_btn.setEnabled(pending_id is not None)
        self._reject_btn.setEnabled(pending_id is not None)
        self._send_btn.setEnabled(pending_id is None)

    def _refresh_history(self, history):
        self._history.clear()
        active = history.get("active_revision", "")
        for entry in history.get("revisions", []):
            item = QtWidgets.QListWidgetItem(format_history_row(entry, active))
            item.setData(QtCore.Qt.UserRole, entry)
            self._history.addItem(item)

    def _on_connect(self):
        port = self._port_spin.value()
        self._status.setText("connecting...")

        def work():
            client = AturbClient(port)
            manifest = client.get_manifest()
            history = client.get_history()
            active_id = history.get("active_revision", "")
            active_path = None
            candidate_path = None
            if has_active_part(manifest):
                active_path = self._doc_sync.next_cache_path(
                    "active", active_id)
                client.download("native_file", active_path)
            pending = history.get("pending_revision")
            if pending:
                candidate_path = self._doc_sync.next_cache_path(
                    "candidate", pending)
                client.download_pending("native_file", candidate_path)
            return {"manifest": manifest, "history": history,
                    "active_path": active_path, "candidate_path": candidate_path,
                    "active_id": active_id, "pending_id": pending}

        def on_ok(result):
            self._client = AturbClient(port)
            if result["active_path"]:
                self._doc_sync.open_active(result["active_path"])
            if result["candidate_path"]:
                self._doc_sync.open_candidate(result["candidate_path"])
            self._refresh_history(result["history"])
            if result["pending_id"]:
                self._set_pending(result["pending_id"])
                self._status.setText(
                    f"connected — active revision {result['active_id']} "
                    f"(pending {result['pending_id']})")
            elif has_active_part(result["manifest"]):
                self._status.setText(
                    f"connected — active revision {result['active_id']}")
            else:
                self._status.setText(
                    "connected — empty workspace (ready to generate)")
        self._run_async(work, on_ok)

    def _on_send(self):
        text = self._instruction.toPlainText().strip()
        if not text:
            self._status.setText("enter an instruction first")
            return
        if self._client is None:
            self._status.setText("connect first")
            return
        self._status.setText("working...")

        def work():
            manifest = self._client.get_manifest()
            if has_active_part(manifest):
                result = self._client.edit(text)
                if result.get("status") == "pending":
                    rev_id = result.get("revision_id", "")
                    cand = self._doc_sync.next_cache_path("candidate", rev_id)
                    self._client.download_pending("native_file", cand)
                    result["_candidate_path"] = str(cand)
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
            result = payload["result"]
            history = result.get("_history", {})
            if payload["kind"] == "edit":
                status = result.get("status")
                if status == "pending":
                    cand = result.get("_candidate_path")
                    if cand:
                        self._doc_sync.open_candidate(cand)
                    self._report.setPlainText(result.get("report_text", ""))
                    self._set_pending(result.get("revision_id"))
                    self._status.setText("pending — review the candidate")
                elif status == "question":
                    self._report.setPlainText(
                        f"QUESTION: {result.get('question', '')}")
                    self._status.setText("the agent has a question")
                    self._instruction.setFocus()
                elif status == "error":
                    self._report.setPlainText(
                        f"{result.get('stop_reason', 'error')}: {result.get('error', '')}")
                    self._status.setText("edit failed")
                self._refresh_history(history)
            else:
                status = result.get("status")
                if status == "ok":
                    active = result.get("_active_path")
                    if active:
                        self._doc_sync.open_active(active)
                    self._report.clear()
                    self._status.setText("generated")
                else:
                    self._report.setPlainText(
                        f"{result.get('stop_reason', 'error')}: {result.get('error', '')}")
                    self._status.setText("generation failed")
                self._refresh_history(history)
        self._run_async(work, on_ok)

    def _on_approve(self):
        if not self._pending_id:
            return
        pending_id = self._pending_id

        def work():
            self._client.approve(pending_id)
            history = self._client.get_history()
            active = self._doc_sync.next_cache_path("active", pending_id)
            self._client.download("native_file", active)
            return {"history": history, "active_path": str(active)}

        def on_ok(result):
            self._doc_sync.close_candidate()
            self._doc_sync.open_active(result["active_path"])
            self._refresh_history(result["history"])
            self._report.clear()
            self._set_pending(None)
            self._status.setText(f"approved {pending_id}")
        self._run_async(work, on_ok)

    def _on_reject(self):
        if not self._pending_id:
            return
        pending_id = self._pending_id

        def work():
            self._client.reject(pending_id)
            history = self._client.get_history()
            return {"history": history}

        def on_ok(result):
            self._doc_sync.close_candidate()
            self._refresh_history(result["history"])
            self._report.clear()
            self._set_pending(None)
            self._status.setText(f"rejected {pending_id}")
        self._run_async(work, on_ok)

    def _on_rollback(self):
        item = self._history.currentItem()
        if item is None:
            self._status.setText("select a revision to roll back to")
            return
        entry = item.data(QtCore.Qt.UserRole)
        if not entry or entry.get("status") != "ok":
            self._status.setText("select a verified revision to roll back to")
            return
        rev_id = entry.get("id")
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
            self._status.setText(f"rolled back to {rev_id}")
        self._run_async(work, on_ok)
