"""Feed card widgets for the ATURB FreeCAD panel.

PySide2 only. Every card is a lightweight ``QFrame`` that paints through the
panel stylesheet. Body text is selectable; nothing here talks to the network.
"""

from __future__ import annotations

from PySide import QtCore, QtGui, QtWidgets

from clients.freecad_panel.view_models import (
    ConstructResultCard as ConstructResultModel,
)
from clients.freecad_panel.view_models import (
    DiffCardModel,
)

THUMBNAIL_MAX_WIDTH_PX = 280  # starting default


class PromptEdit(QtWidgets.QPlainTextEdit):
    """A plain-text prompt that emits ``submit_requested`` on Ctrl+Enter."""

    submit_requested = QtCore.Signal()

    def keyPressEvent(self, event):
        if (event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter)
                and event.modifiers() & QtCore.Qt.ControlModifier):
            self.submit_requested.emit()
            return
        super().keyPressEvent(event)


def make_frame(name):
    """Create a styled QFrame with the given object name."""
    frame = QtWidgets.QFrame()
    frame.setObjectName(name)
    frame.setAttribute(QtCore.Qt.WA_StyledBackground, True)
    return frame


def make_label(text, name, wrap=False):
    """Create a QLabel with the given object name."""
    label = QtWidgets.QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(wrap)
    return label


def make_button(text, name, slot):
    """Create a QPushButton wired to ``slot``."""
    button = QtWidgets.QPushButton(text)
    button.setObjectName(name)
    button.clicked.connect(slot)
    return button


def make_toggle(text, slot, checked=False):
    """Create a checkable QPushButton wired to ``slot``."""
    button = QtWidgets.QPushButton(text)
    button.setObjectName("AturbHeaderToggle")
    button.setCheckable(True)
    button.setChecked(checked)
    button.toggled.connect(slot)
    return button


def _make_label(text, object_name, wrap=True, selectable=True):
    label = QtWidgets.QLabel(text)
    label.setObjectName(object_name)
    label.setWordWrap(wrap)
    if selectable:
        label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
    return label


def _card_layout(frame):
    layout = QtWidgets.QVBoxLayout(frame)
    layout.setContentsMargins(10, 8, 10, 8)
    layout.setSpacing(4)
    return layout


def _styled_frame(object_name):
    frame = QtWidgets.QFrame()
    frame.setObjectName(object_name)
    frame.setAttribute(QtCore.Qt.WA_StyledBackground, True)
    return frame


class WelcomeCard(QtWidgets.QFrame):
    """The empty-state card shown before the first message."""

    def __init__(self, title: str, hint: str, parent=None):
        super().__init__(parent)
        self.setObjectName("AturbWelcomeCard")
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        layout = _card_layout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.addWidget(_make_label(
            title, "AturbWelcomeTitle", wrap=False, selectable=False))
        layout.addWidget(_make_label(hint, "AturbWelcomeHint"))


class UserBubbleCard(QtWidgets.QFrame):
    """A compact card for one instruction the user sent."""

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.setObjectName("AturbUserCard")
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        layout = _card_layout(self)
        layout.addWidget(_make_label("YOU", "AturbCardLabel",
                         wrap=False, selectable=False))
        layout.addWidget(_make_label(text, "AturbCardBody"))


class QuestionCard(QtWidgets.QFrame):
    """A clarifying question from the agent; no approval is pending."""

    def __init__(self, question: str, parent=None):
        super().__init__(parent)
        self.setObjectName("AturbQuestionCard")
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        layout = _card_layout(self)
        layout.addWidget(_make_label("ATURB · Question", "AturbCardLabel",
                                     wrap=False, selectable=False))
        layout.addWidget(_make_label(question, "AturbCardBody"))
        layout.addWidget(_make_label(
            "Answer in the composer below — no approval is pending.",
            "AturbCardMuted", selectable=False))


class WorkingCard(QtWidgets.QFrame):
    """An honest in-flight indicator: operation label plus elapsed seconds."""

    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        self.setObjectName("AturbWorkingCard")
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        self._label = label
        self._elapsed = 0
        self._stage = ""
        layout = _card_layout(self)
        layout.addWidget(_make_label("ATURB · Working", "AturbCardLabel",
                                     wrap=False, selectable=False))
        self._body = _make_label(self._text(), "AturbCardBody")
        layout.addWidget(self._body)

    def _text(self) -> str:
        if self._stage:
            return f"{self._label} — {self._stage} ({self._elapsed}s)"
        return f"{self._label} ({self._elapsed}s)"

    def set_elapsed(self, seconds: int) -> None:
        self._elapsed = max(0, int(seconds))
        self._body.setText(self._text())

    def set_stage(self, stage: str) -> None:
        self._stage = (stage or "").strip()
        self._body.setText(self._text())


class CadDiffCard(QtWidgets.QFrame):
    """The proposed revision: parameter diffs, measured deltas, warnings, raw report."""

    def __init__(self, model: DiffCardModel, render_path=None, parent=None):
        super().__init__(parent)
        self.setObjectName("AturbDiffCard")
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        layout = _card_layout(self)
        header = QtWidgets.QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.addWidget(_make_label(model.title, "AturbDiffTitle",
                                     wrap=False, selectable=False))
        header.addStretch(1)
        header.addWidget(_make_label("Pending review", "AturbDiffPill",
                                     wrap=False, selectable=False))
        layout.addLayout(header)
        self._add_thumbnail(layout, render_path)
        if model.param_diffs:
            layout.addWidget(_make_label("Parameters", "AturbCardLabel",
                                         wrap=False, selectable=False))
            for row in model.param_diffs:
                layout.addWidget(_make_label(
                    f"{row.name}   {row.before} -> {row.after}", "AturbMono"))
        if model.metric_deltas:
            layout.addWidget(_make_label("Measured", "AturbCardLabel",
                                         wrap=False, selectable=False))
            for row in model.metric_deltas:
                layout.addWidget(_make_label(
                    f"{row.name}   {row.before} -> {row.after}", "AturbMono"))
        if model.unchanged_count is not None:
            layout.addWidget(_make_label(
                f"{model.unchanged_count} unchanged parameter(s)",
                "AturbCardMuted", wrap=False, selectable=False))
        if model.warnings:
            layout.addWidget(self._warning_box(model.warnings))
        if model.report_text:
            self._add_raw_report(layout, model)

    def _add_thumbnail(self, layout, render_path):
        """Show the render of the proposed revision, when there is one.

        The image is scaled against a fixed width, never against the width of
        the card: the card has no layout yet while it is built, so its width
        would collapse the image or blow out the dock.
        """
        if not render_path:
            return
        pixmap = QtGui.QPixmap(str(render_path))
        if pixmap.isNull():
            return
        scaled = pixmap.scaled(
            THUMBNAIL_MAX_WIDTH_PX, THUMBNAIL_MAX_WIDTH_PX,
            QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        label = QtWidgets.QLabel()
        label.setObjectName("AturbDiffThumbnail")
        label.setAlignment(QtCore.Qt.AlignCenter)
        label.setPixmap(scaled)
        layout.addWidget(label)

    def _warning_box(self, warnings):
        box = _styled_frame("AturbWarningBox")
        box_layout = QtWidgets.QVBoxLayout(box)
        box_layout.setContentsMargins(8, 6, 8, 6)
        box_layout.setSpacing(2)
        box_layout.addWidget(_make_label("Warnings", "AturbWarningTitle",
                                         wrap=False, selectable=False))
        for warning in warnings:
            box_layout.addWidget(_make_label(
                f"• {warning}", "AturbWarningText"))
        return box

    def _add_raw_report(self, layout, model):
        auto = not model.param_diffs and not model.metric_deltas
        self._raw_toggle = QtWidgets.QPushButton(
            "Hide raw report" if auto else "Show raw report")
        self._raw_toggle.setObjectName("AturbRawToggle")
        self._raw_toggle.setCheckable(True)
        self._raw_toggle.setChecked(auto)
        self._raw_toggle.toggled.connect(self._toggle_raw)
        layout.addWidget(self._raw_toggle)
        self._raw = QtWidgets.QPlainTextEdit()
        self._raw.setObjectName("AturbRawReport")
        self._raw.setReadOnly(True)
        self._raw.setPlainText(model.report_text)
        self._raw.setMaximumHeight(160)
        self._raw.setVisible(auto)
        layout.addWidget(self._raw)

    def _toggle_raw(self, checked: bool) -> None:
        self._raw.setVisible(checked)
        self._raw_toggle.setText(
            "Hide raw report" if checked else "Show raw report")


class ReceiptCard(QtWidgets.QFrame):
    """A compact one-line outcome card (Approved / Rejected / Rolled back / Generated)."""

    def __init__(self, text: str, variant: str = "ok", parent=None):
        super().__init__(parent)
        self.setObjectName("AturbReceiptCard")
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        self.setProperty("variant", variant)
        layout = _card_layout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.addWidget(_make_label(text, "AturbReceiptText"))


class ConstructResultCard(QtWidgets.QFrame):
    """A compact summary of a multi-step construct run."""

    def __init__(self, model: ConstructResultModel, parent=None):
        super().__init__(parent)
        self.setObjectName("AturbConstructCard")
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        layout = _card_layout(self)
        layout.addWidget(_make_label(model.title, "AturbCardLabel",
                                     wrap=False, selectable=False))
        for line in model.lines:
            layout.addWidget(_make_label(line, "AturbCardBody"))


class ErrorCard(QtWidgets.QFrame):
    """A clean error card; never shows a Python traceback."""

    def __init__(self, message: str, parent=None):
        super().__init__(parent)
        self.setObjectName("AturbErrorCard")
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        layout = _card_layout(self)
        layout.addWidget(_make_label("ATURB · Error", "AturbCardLabel",
                                     wrap=False, selectable=False))
        layout.addWidget(_make_label(message, "AturbCardBody"))
