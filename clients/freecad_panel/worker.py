"""A background worker thread for the ATURB panel.

The worker runs one callable off the GUI thread and emits the result or the
exception back to the panel. It never touches the GUI directly.
"""

from __future__ import annotations

from PySide import QtCore


class CallWorker(QtCore.QThread):
    """Run one callable on a background thread and emit the outcome."""

    succeeded = QtCore.Signal(object)
    failed = QtCore.Signal(object)

    def __init__(self, fn, *args, parent=None):
        super().__init__(parent)
        self._fn = fn
        self._args = args

    def run(self) -> None:
        try:
            result = self._fn(*self._args)
        except Exception as exc:
            self.failed.emit(exc)
            return
        self.succeeded.emit(result)
