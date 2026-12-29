"""Build the widget tree of the ATURB dock panel.

PySide2 only. Kept separate from ``panel.py`` so the panel class stays
readable; every widget is created here and wired to the panel's slots.
"""

from __future__ import annotations

from pathlib import Path

from PySide import QtCore, QtWidgets

from clients.freecad_panel.cards import (
    PromptEdit,
    WelcomeCard,
    make_button,
    make_frame,
    make_label,
    make_toggle,
)
from clients.freecad_panel.spec_card import DrawingSpecCard
from clients.freecad_panel.theme import (
    NOTICE_TEXT,
    PROMPT_PLACEHOLDER,
    WELCOME_HINT,
    WELCOME_TITLE,
)
from clients.freecad_panel.trace_card import ActivityTraceCard


def save_dxf_with_dialog(parent, data: bytes, filename: str) -> bool:
    """Prompt for a save path and write the DXF bytes; return True on save."""
    path, _ = QtWidgets.QFileDialog.getSaveFileName(
        parent, "Save flat DXF", filename, "DXF Files (*.dxf)")
    if not path:
        return False
    Path(path).write_bytes(data)
    return True


def export_dxf(panel) -> None:
    """Fetch the flat-pattern DXF on a worker and prompt to save it."""
    if panel._client is None:
        return

    def work():
        return panel._client.fetch_flat_pattern_dxf()

    def on_ok(result):
        save_dxf_with_dialog(panel, result[0], result[1])
    panel._run_async(work, on_ok)


def build_panel_ui(panel, default_port: int) -> None:
    """Create the panel's widget tree and attach it to ``panel``."""
    root = QtWidgets.QWidget()
    root.setObjectName("AturbDockRoot")
    root.setAttribute(QtCore.Qt.WA_StyledBackground, True)
    layout = QtWidgets.QVBoxLayout(root)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)

    header = QtWidgets.QWidget()
    header.setObjectName("AturbHeaderBar")
    header.setAttribute(QtCore.Qt.WA_StyledBackground, True)
    row = QtWidgets.QHBoxLayout(header)
    row.setContentsMargins(10, 6, 10, 6)
    row.setSpacing(8)
    titles = QtWidgets.QVBoxLayout()
    titles.setSpacing(0)
    titles.addWidget(make_label("ATURB", "AturbHeaderTitle"))
    panel._subtitle = make_label("Not connected", "AturbHeaderSubtitle")
    titles.addWidget(panel._subtitle)
    row.addLayout(titles)
    row.addStretch(1)
    panel._status_pill = make_label("Disconnected", "AturbStatusPill")
    panel._status_pill.setProperty("state", "muted")
    row.addWidget(panel._status_pill)
    panel._history_toggle = make_toggle(
        "History (0)", panel._on_history_toggle)
    row.addWidget(panel._history_toggle)
    panel._port_toggle = make_toggle("Port", panel._on_port_toggle, True)
    row.addWidget(panel._port_toggle)
    layout.addWidget(header)

    drawer = make_frame("AturbConnectDrawer")
    outer = QtWidgets.QVBoxLayout(drawer)
    outer.setContentsMargins(10, 6, 10, 6)
    outer.setSpacing(4)
    row = QtWidgets.QHBoxLayout()
    row.setSpacing(6)
    row.addWidget(make_label("Port", "AturbCardMuted"))
    panel._port_spin = QtWidgets.QSpinBox()
    panel._port_spin.setRange(1, 65535)
    panel._port_spin.setValue(default_port)
    row.addWidget(panel._port_spin)
    panel._connect_btn = make_button(
        "Connect", "AturbConnectBtn", panel._on_connect)
    row.addWidget(panel._connect_btn)
    row.addStretch(1)
    outer.addLayout(row)
    panel._connection_status = make_label(
        "Not connected", "AturbConnectionStatus", wrap=True)
    outer.addWidget(panel._connection_status)
    outer.addWidget(make_label(NOTICE_TEXT, "AturbNotice", wrap=True))
    panel._connect_drawer = drawer
    layout.addWidget(drawer)

    drawer = make_frame("AturbHistoryDrawer")
    hlayout = QtWidgets.QVBoxLayout(drawer)
    hlayout.setContentsMargins(10, 6, 10, 6)
    hlayout.setSpacing(4)
    panel._history = QtWidgets.QListWidget()
    panel._history.setObjectName("AturbHistoryList")
    panel._history.setMaximumHeight(140)
    hlayout.addWidget(panel._history)
    panel._rollback_btn = make_button(
        "Rollback to Selected", "AturbRollbackBtn", panel._on_rollback)
    hlayout.addWidget(panel._rollback_btn)
    drawer.setVisible(False)
    panel._history_drawer = drawer
    layout.addWidget(drawer)

    panel._trace_card = ActivityTraceCard()
    layout.addWidget(panel._trace_card)

    panel._spec_card = DrawingSpecCard()
    panel._spec_card.drawing_selected.connect(
        lambda path: start_read(panel, path))
    panel._spec_card.confirm_requested.connect(lambda: start_confirm(panel))
    panel._spec_card.build_requested.connect(lambda: start_build(panel))
    layout.addWidget(panel._spec_card)

    panel._feed_scroll = QtWidgets.QScrollArea()
    panel._feed_scroll.setObjectName("AturbFeedScroll")
    panel._feed_scroll.setWidgetResizable(True)
    panel._feed_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
    panel._feed_scroll.setHorizontalScrollBarPolicy(
        QtCore.Qt.ScrollBarAlwaysOff)
    container = QtWidgets.QWidget()
    container.setObjectName("AturbFeedContainer")
    container.setAttribute(QtCore.Qt.WA_StyledBackground, True)
    panel._feed_layout = QtWidgets.QVBoxLayout(container)
    panel._feed_layout.setContentsMargins(10, 10, 10, 10)
    panel._feed_layout.setSpacing(8)
    panel._welcome_card = WelcomeCard(WELCOME_TITLE, WELCOME_HINT)
    panel._feed_layout.addWidget(panel._welcome_card)
    panel._feed_layout.addStretch(1)
    panel._feed_scroll.setWidget(container)
    layout.addWidget(panel._feed_scroll, 1)

    flat_bar = make_frame("AturbFlatPatternBar")
    flat_row = QtWidgets.QHBoxLayout(flat_bar)
    flat_row.setContentsMargins(10, 6, 10, 6)
    flat_row.setSpacing(8)
    panel._flat_pattern_label = make_label(
        "", "AturbFlatPatternLabel", wrap=True)
    flat_row.addWidget(panel._flat_pattern_label, 1)
    panel._export_dxf_btn = make_button(
        "Export DXF", "AturbExportDxfBtn", panel._on_export_dxf)
    flat_row.addWidget(panel._export_dxf_btn)
    flat_bar.setVisible(False)
    panel._flat_pattern_bar = flat_bar
    layout.addWidget(flat_bar)

    bar = make_frame("AturbReviewBar")
    row = QtWidgets.QHBoxLayout(bar)
    row.setContentsMargins(10, 6, 10, 6)
    row.setSpacing(8)
    row.addWidget(make_label(
        "Candidate open in FreeCAD", "AturbReviewHint"))
    row.addStretch(1)
    panel._approve_btn = make_button(
        "Approve", "AturbApproveBtn", panel._on_approve)
    row.addWidget(panel._approve_btn)
    panel._reject_btn = make_button(
        "Reject", "AturbRejectBtn", panel._on_reject)
    row.addWidget(panel._reject_btn)
    bar.setVisible(False)
    panel._review_bar = bar
    layout.addWidget(bar)

    panel._selection_chip = make_label("", "AturbSelectionChip")
    panel._selection_chip.setVisible(False)
    layout.addWidget(panel._selection_chip)

    bar = make_frame("AturbComposerBar")
    row = QtWidgets.QHBoxLayout(bar)
    row.setContentsMargins(10, 8, 10, 8)
    row.setSpacing(8)
    panel._mode_combo = QtWidgets.QComboBox()
    panel._mode_combo.setObjectName("AturbModeCombo")
    panel._mode_combo.addItems(["Generate", "Edit", "Construct"])
    row.addWidget(panel._mode_combo)
    panel._prompt = PromptEdit()
    panel._prompt.setObjectName("AturbPromptInput")
    panel._prompt.setPlaceholderText(PROMPT_PLACEHOLDER)
    panel._prompt.setFixedHeight(68)
    panel._prompt.submit_requested.connect(panel._on_send)
    row.addWidget(panel._prompt, 1)
    panel._send_btn = make_button("Send", "AturbSendBtn", panel._on_send)
    row.addWidget(panel._send_btn)
    panel._cancel_btn = make_button(
        "Cancel", "AturbCancelBtn", panel._on_cancel)
    panel._cancel_btn.setVisible(False)
    row.addWidget(panel._cancel_btn)
    layout.addWidget(bar)

    panel.setWidget(root)
    panel._set_badge("disconnected")
    panel._set_busy(False)


def _ready(panel) -> bool:
    if panel._client is None:
        panel._spec_card.set_status("Connect to the ATURB server first.", True)
        return False
    return True


def start_read(panel, path: Path) -> None:
    if not _ready(panel):
        return
    panel._start_working("Reading drawing...")
    panel._set_busy(True)
    panel._run_async(lambda: panel._client.read_drawing(path),
                     lambda result: _spec_ok(panel, result), lambda exc: _spec_error(panel, exc))


def start_confirm(panel) -> None:
    if not _ready(panel):
        return
    payload = panel._spec_card.collect_confirmation()
    panel._start_working("Confirming spec...")
    panel._set_busy(True)
    panel._run_async(lambda: panel._client.confirm_spec(**payload),
                     lambda result: _spec_ok(panel, result), lambda exc: _spec_error(panel, exc))


def start_build(panel) -> None:
    if not _ready(panel) or not panel._spec_card.build_enabled():
        return
    panel._start_working("Building from spec...")
    panel._set_busy(True)

    def work():
        result = panel._client.construct_part(None, use_confirmed_spec=True)
        result["_history"] = panel._client.get_history()
        result["_spec"] = panel._client.fetch_spec()
        return {"kind": "construct", "result": result}

    panel._run_async(work, lambda payload: _build_ok(panel, payload),
                     lambda exc: _spec_error(panel, exc))


def _spec_ok(panel, result) -> None:
    panel._stop_working()
    panel._spec_card.set_spec(result)
    panel._set_busy(False)


def _build_ok(panel, payload) -> None:
    panel._stop_working()
    result = payload["result"]
    panel._handle_construct_result(result)
    panel._spec_card.set_spec(result.get("_spec") or {"present": False})


def _spec_error(panel, exc) -> None:
    panel._stop_working()
    panel._spec_card.set_status(str(exc), True)
    panel._set_busy(False)
