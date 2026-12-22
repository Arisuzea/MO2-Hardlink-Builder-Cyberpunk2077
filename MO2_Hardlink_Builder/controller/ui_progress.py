"""Qt worker thread and native QProgressDialog wrapper for Deploy and Restore."""

from .ui_progress_trackers import ProgressSnapshot

from ..qt_compat import (
    QObject,
    QProgressDialog,
    QThread,
    QTimer,
    WINDOW_FLAG_CLOSE,
    WINDOW_MODAL,
    pyqtSignal,
)


class OperationWorker(QThread):
    done = pyqtSignal(bool, str, object)

    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    def run(self):
        try:
            result = self._fn()
            self.done.emit(True, "", result)
        except Exception as exc:
            self.done.emit(False, str(exc), None)


class _LockedProgressDialog(QProgressDialog):
    """Progress dialog that cannot be dismissed until the worker finishes."""

    def __init__(self, parent):
        super().__init__("Preparing...", "", 0, 0, parent)
        self._allow_close = False

    def finish_and_close(self):
        self._allow_close = True
        self.close()

    def reject(self):
        return

    def closeEvent(self, event):
        if self._allow_close:
            super().closeEvent(event)
        else:
            event.ignore()


class OperationProgress(QObject):
    """Own the QProgressDialog, poll tracker, and worker thread on the UI side."""

    finished = pyqtSignal(bool, str, object)

    def __init__(self, parent, title, tracker):
        super().__init__(parent)
        self._parent = parent
        self._tracker = tracker
        self._worker = None
        self._dialog = _LockedProgressDialog(parent)
        self._dialog.setWindowTitle(str(title))
        self._dialog.setCancelButton(None)
        self._dialog.setMinimumDuration(0)
        self._dialog.setAutoClose(False)
        self._dialog.setAutoReset(False)
        self._dialog.setWindowModality(WINDOW_MODAL)
        try:
            self._dialog.setWindowFlag(WINDOW_FLAG_CLOSE, False)
        except Exception:
            pass
        self._dialog.setMinimumWidth(440)
        self._dialog.setValue(0)
        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._poll)

    def start(self, fn):
        self._apply(self._tracker.poll())
        self._dialog.show()
        self._timer.start()
        self._worker = OperationWorker(fn)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _apply(self, snapshot: ProgressSnapshot):
        if not isinstance(snapshot, ProgressSnapshot):
            return
        if snapshot.total > 0:
            self._dialog.setRange(0, int(snapshot.total))
            self._dialog.setValue(max(0, min(int(snapshot.value), int(snapshot.total))))
        else:
            self._dialog.setRange(0, 0)
        self._dialog.setLabelText(snapshot.label)

    def _poll(self):
        try:
            self._apply(self._tracker.poll())
        except Exception:
            return

    def _on_done(self, success, message, result):
        self._timer.stop()
        try:
            self._apply(self._tracker.poll())
        except Exception:
            pass
        self._dialog.finish_and_close()
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.wait(1000)
            worker.deleteLater()
        self.finished.emit(bool(success), str(message), result)
        self.deleteLater()
