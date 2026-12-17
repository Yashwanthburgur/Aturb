"""Drawing-spec card and background workflows for the dock panel."""

from __future__ import annotations

from pathlib import Path

from PySide import QtCore, QtWidgets


def spec_badge(payload: dict) -> str:
    if not payload or not payload.get("present"):
        return "No drawing"
    status = (payload.get("spec") or {}).get("status")
    return "Confirmed" if status == "confirmed" else "Pending confirmation"


def open_unknowns(payload: dict) -> list[dict]:
    spec = (payload or {}).get("spec") or {}
    return [item for item in spec.get("unknowns") or [] if not item.get("resolved_answer")]


def spec_summary_lines(payload: dict) -> list[str]:
    if not payload or not payload.get("present"):
        return []
    notes = (payload.get("spec") or {}).get("notes") or {}
    thickness, holes = notes.get("thickness_mm"), notes.get("hole_count")
    diameters = notes.get("hole_diameters_mm") or []
    return [f"Material: {notes.get('material', 'unknown')}",
            f"Thickness: {'unknown' if thickness is None else str(thickness) + ' mm'}",
            f"Units: {notes.get('units', 'unknown')}", f"Scale: {notes.get('scale', 'unknown')}",
            f"Holes: {'unknown' if holes is None else holes}",
            "Diameters: " + (", ".join(str(value) for value in diameters) or "none")]


def spec_dimensions_summary(payload: dict) -> str:
    if not payload or not payload.get("present"):
        return ""
    dimensions = (payload.get("spec") or {}).get("dimensions") or []
    return f"{len(dimensions)} dimension(s) · {len(open_unknowns(payload))} open question(s)"


def spec_issues_text(payload: dict) -> str:
    issues = (payload or {}).get("issues") or []
    if not issues:
        return "No consistency issues."
    return "\n".join(f"{item.get('severity', '')} {item.get('code', '')}: {item.get('message', '')}"
                     for item in issues)


def spec_check_lines(payload: dict) -> list[str]:
    return [f"[{'PASS' if item.get('passed') else 'FAIL'}] {item.get('name', '')}: "
            f"expected={item.get('expected', '')} actual={item.get('actual', '')}"
            for item in (payload or {}).get("spec_checks") or []]


def _label(name: str, text: str = "") -> QtWidgets.QLabel:
    label = QtWidgets.QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


def _button(name: str, text: str, slot) -> QtWidgets.QPushButton:
    button = QtWidgets.QPushButton(text)
    button.setObjectName(name)
    button.clicked.connect(slot)
    return button


class DrawingSpecCard(QtWidgets.QFrame):
    drawing_selected = QtCore.Signal(object)
    confirm_requested = QtCore.Signal()
    build_requested = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("AturbSpecCard")
        self._payload = {"present": False}
        self._unknown_inputs = {}
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(8, 6, 8, 6)
        outer.setSpacing(5)
        header = QtWidgets.QHBoxLayout()
        self._toggle = QtWidgets.QToolButton()
        self._toggle.setObjectName("AturbSpecToggle")
        self._toggle.setText("Drawing Spec")
        self._toggle.setCheckable(True)
        self._toggle.setChecked(True)
        header.addWidget(self._toggle)
        self._badge = _label("AturbSpecBadge", "No drawing")
        header.addWidget(self._badge)
        header.addStretch(1)
        self._attach = _button("AturbSpecAttachBtn",
                               "Attach Drawing", self._choose)
        header.addWidget(self._attach)
        outer.addLayout(header)
        self._body = QtWidgets.QWidget()
        body = QtWidgets.QVBoxLayout(self._body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(4)
        self._summary = _label("AturbSpecSummary", "No drawing attached.")
        body.addWidget(self._summary)
        self._notes = _label("AturbSpecNotes")
        body.addWidget(self._notes)
        projection_row = QtWidgets.QHBoxLayout()
        projection_row.addWidget(QtWidgets.QLabel("Projection angle"))
        self._projection = QtWidgets.QComboBox()
        self._projection.setObjectName("AturbSpecProjection")
        self._projection.addItems(["unknown", "first", "third"])
        projection_row.addWidget(self._projection)
        body.addLayout(projection_row)
        self._dimensions = _label("AturbSpecDimensions")
        body.addWidget(self._dimensions)
        self._issues = _label("AturbSpecIssues")
        body.addWidget(self._issues)
        self._unknowns = QtWidgets.QVBoxLayout()
        body.addLayout(self._unknowns)
        buttons = QtWidgets.QHBoxLayout()
        self._confirm = _button("AturbSpecConfirmBtn",
                                "Confirm Spec", self.confirm_requested.emit)
        buttons.addWidget(self._confirm)
        self._build = _button("AturbSpecBuildBtn",
                              "Build from Spec", self.build_requested.emit)
        buttons.addWidget(self._build)
        body.addLayout(buttons)
        self._checks = _label("AturbSpecChecks")
        body.addWidget(self._checks)
        self._status = _label("AturbSpecStatus")
        self._status.hide()
        body.addWidget(self._status)
        outer.addWidget(self._body)
        self._toggle.toggled.connect(self._body.setVisible)
        self.set_spec(self._payload)

    def _choose(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Attach drawing", "", "Drawings (*.png *.jpg *.jpeg *.pdf)")
        if path:
            self.drawing_selected.emit(Path(path))

    def _clear_unknowns(self) -> None:
        while self._unknowns.count():
            item = self._unknowns.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._unknown_inputs.clear()

    def set_spec(self, payload: dict) -> None:
        self._payload = payload or {"present": False}
        present = bool(self._payload.get("present"))
        spec = self._payload.get("spec") or {}
        notes = spec.get("notes") or {}
        self._badge.setText(spec_badge(self._payload))
        self._summary.setText(spec.get("summary", "")
                              if present else "No drawing attached.")
        self._notes.setText("\n".join(spec_summary_lines(self._payload)))
        self._projection.blockSignals(True)
        self._projection.setCurrentText(
            notes.get("projection_angle", "unknown"))
        self._projection.blockSignals(False)
        self._dimensions.setText(spec_dimensions_summary(self._payload))
        self._issues.setText(spec_issues_text(self._payload))
        self._clear_unknowns()
        for item in open_unknowns(self._payload):
            question = _label("", str(item.get("question", "")))
            edit = QtWidgets.QLineEdit()
            edit.setObjectName(f"spec_unknown_{item.get('id', '')}")
            edit.setPlaceholderText("Answer required")
            self._unknowns.addWidget(question)
            self._unknowns.addWidget(edit)
            self._unknown_inputs[str(item.get("id"))] = edit
        self._checks.setText("\n".join(spec_check_lines(self._payload)))
        self._confirm.setEnabled(present)
        self._build.setEnabled(present and spec.get("status") == "confirmed")
        self._body.setVisible(self._toggle.isChecked())

    def collect_confirmation(self) -> dict:
        answers = {key: edit.text().strip() for key, edit in self._unknown_inputs.items()
                   if edit.text().strip()}
        return {"overrides": {"projection_angle": self._projection.currentText()},
                "answers": answers, "allow_unresolved": False}

    def set_status(self, message: str, is_error: bool = False) -> None:
        self._status.setText(message)
        self._status.setProperty("error", is_error)
        self._status.setVisible(bool(message))

    def set_busy(self, busy: bool) -> None:
        self._attach.setEnabled(not busy)
        self._confirm.setEnabled(
            not busy and bool(self._payload.get("present")))
        confirmed = (self._payload.get("spec") or {}
                     ).get("status") == "confirmed"
        self._build.setEnabled(not busy and confirmed)
        self._projection.setEnabled(not busy)

    def build_enabled(self) -> bool:
        return self._build.isEnabled()
