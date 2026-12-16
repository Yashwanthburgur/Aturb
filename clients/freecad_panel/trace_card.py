"""Compact activity trace widgets and guarded background polling for the panel."""
from __future__ import annotations

from PySide import QtCore, QtWidgets

from clients.freecad_panel.view_models import (
    trace_duration,
    trace_header,
    trace_payload_text,
)
from clients.freecad_panel.worker import CallWorker

TRACE_POLL_MS = 1000  # starting default
TRACE_PLACEHOLDER = ("No trace events yet — run Edit, Generate, or Construct "
                     "to inspect prompts and steps.")


class ActivityTraceCard(QtWidgets.QFrame):
    """A collapsible, read-only list of execution events."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("AturbTraceCard")
        self._events = []
        self._rows = []
        self._seq = 0
        self._run_id = None
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 5, 8, 5)
        layout.setSpacing(4)
        self._header = QtWidgets.QPushButton("Agent Trace")
        self._header.setObjectName("AturbTraceHeader")
        self._header.setCheckable(True)
        self._header.setChecked(True)
        layout.addWidget(self._header)
        self._placeholder = QtWidgets.QLabel(TRACE_PLACEHOLDER)
        self._placeholder.setObjectName("AturbTracePlaceholder")
        self._placeholder.setWordWrap(True)
        layout.addWidget(self._placeholder)
        self._body = QtWidgets.QScrollArea()
        self._body.setObjectName("AturbTraceScroll")
        self._body.setWidgetResizable(True)
        self._body.setFrameShape(QtWidgets.QFrame.NoFrame)
        self._body.setMaximumHeight(230)
        container = QtWidgets.QWidget()
        self._rows_layout = QtWidgets.QVBoxLayout(container)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(4)
        self._body.setWidget(container)
        self._body.setVisible(False)
        self._header.toggled.connect(self._on_toggled)
        layout.addWidget(self._body)

    def _on_toggled(self, checked: bool) -> None:
        self._body.setVisible(checked and bool(self._events))

    def clear(self) -> None:
        self._events = []
        self._rows = []
        self._seq = 0
        self._run_id = None
        while self._rows_layout.count():
            item = self._rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._rows_layout.addStretch(1)
        self._header.setText("Agent Trace")
        self._placeholder.setVisible(True)
        self._body.setVisible(False)

    def apply_payload(self, payload: dict) -> None:
        if not isinstance(payload, dict):
            return
        run_id = payload.get("run_id")
        if self._run_id and run_id and run_id != self._run_id:
            self.clear()
        self._run_id = run_id or self._run_id
        for event in payload.get("events") or []:
            if not isinstance(event, dict):
                continue
            try:
                seq = int(event.get("seq", 0))
            except (TypeError, ValueError):
                continue
            if seq <= self._seq:
                continue
            self._events.append(event)
            self._add_row(event)
            self._seq = seq
        if self._events:
            self._placeholder.setVisible(False)
            self._body.setVisible(self._header.isChecked())
        self._header.setText("Agent Trace · " + trace_header(
            self._events, bool(payload.get("in_progress"))))

    def set_trace(self, payload: dict) -> None:
        self.clear()
        self.apply_payload(payload)

    def _add_row(self, event: dict) -> None:
        frame = QtWidgets.QFrame()
        frame.setObjectName("AturbTraceRow")
        outer = QtWidgets.QVBoxLayout(frame)
        outer.setContentsMargins(6, 4, 6, 4)
        outer.setSpacing(3)
        summary = QtWidgets.QHBoxLayout()
        status = QtWidgets.QLabel(str(event.get("status") or "ok"))
        status.setObjectName("AturbTraceStatus")
        status.setProperty("state", str(event.get("status") or "ok"))
        summary.addWidget(status)
        title = QtWidgets.QLabel(
            str(event.get("title") or event.get("kind") or "event"))
        title.setObjectName("AturbTraceTitle")
        title.setWordWrap(True)
        summary.addWidget(title, 1)
        payload = event.get("payload") or {}
        meta = trace_duration(event.get("duration_ms"))
        if "input_tokens" in payload or "output_tokens" in payload:
            meta += (" · " if meta else "") + "%s/%s tokens" % (
                payload.get("input_tokens", 0), payload.get("output_tokens", 0))
        summary.addWidget(QtWidgets.QLabel(meta))
        outer.addLayout(summary)
        inspect = QtWidgets.QPushButton("Inspect payload / prompt")
        inspect.setObjectName("AturbTraceInspect")
        outer.addWidget(inspect)
        detail = QtWidgets.QPlainTextEdit()
        detail.setObjectName("AturbTraceDetail")
        detail.setReadOnly(True)
        detail.setPlainText(trace_payload_text(event))
        detail.setMaximumHeight(170)
        detail.setVisible(False)
        outer.addWidget(detail)
        inspect.clicked.connect(
            lambda d=detail, b=inspect: self._toggle_detail(d, b))
        self._rows_layout.addWidget(frame)
        self._rows.append({"frame": frame, "detail": detail, "event": event})

    @staticmethod
    def _toggle_detail(detail, button) -> None:
        visible = not detail.isVisible()
        detail.setVisible(visible)
        button.setText(
            "Hide payload / prompt" if visible else "Inspect payload / prompt")


class TracePollController(QtCore.QObject):
    """Poll on a timer, with one HTTP QThread and one in-flight guard."""

    def __init__(self, panel, card: ActivityTraceCard):
        super().__init__(panel)
        self._panel = panel
        self._card = card
        self._worker = None
        self._in_flight = False
        self._active = False
        self._closed = False
        self._seen_live = False
        self._seq = 0
        self._refresh_pending = False
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(TRACE_POLL_MS)
        self._timer.timeout.connect(self.poll)

    @property
    def in_flight(self) -> bool:
        return self._in_flight

    @property
    def is_polling(self) -> bool:
        return self._timer.isActive()

    def start(self) -> None:
        if self._closed:
            return
        self._card.clear()
        self._seq = 0
        self._seen_live = False
        self._active = True
        self._timer.start()
        self.poll()

    def refresh(self) -> None:
        self._active = False
        if self._in_flight:
            self._refresh_pending = True
            return
        self.poll()

    def poll(self) -> None:
        if self._closed or self._in_flight or self._panel._client is None:
            return
        client = self._panel._client
        after = self._seq
        self._in_flight = True
        worker = CallWorker(
            lambda: client.fetch_trace(after=after), parent=self)
        self._worker = worker
        worker.succeeded.connect(self._on_ok)
        worker.failed.connect(self._on_error)
        worker.finished.connect(self._on_finished)
        worker.start()

    def _on_ok(self, payload: dict) -> None:
        if self._closed:
            return
        self._card.apply_payload(payload)
        self._seq = self._card._seq
        self._seen_live = self._seen_live or bool(payload.get("in_progress"))
        if self._active and self._seen_live and not payload.get("in_progress"):
            self.stop()

    def _on_error(self, _error) -> None:
        self.stop()

    def _on_finished(self) -> None:
        worker = self._worker
        self._worker = None
        self._in_flight = False
        if worker is not None:
            worker.deleteLater()
        if self._refresh_pending:
            self._refresh_pending = False
            self.poll()

    def stop(self) -> None:
        self._active = False
        self._timer.stop()

    def close(self) -> None:
        self._closed = True
        self.stop()
