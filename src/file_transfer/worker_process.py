"""The window's side of a transfer: starts the worker process and talks to it."""

import json
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from file_transfer import files

CANCEL_GRACE_MS = 3000


def worker_command() -> list[str]:
    if getattr(sys, "frozen", False):  # packaged with PyInstaller
        return [sys.executable, "--worker"]
    return [sys.executable, "-m", "file_transfer", "--worker"]


class WorkerProcess(QObject):
    """Runs one transfer. `finished` is always emitted exactly once, at the end."""

    event = Signal(dict)
    finished = Signal()

    def __init__(self, job: dict, parent: QObject | None = None):
        super().__init__(parent)
        self._workspace = None
        self._ended = False  # True once the worker reported "done" or a problem
        self._cancelling = False
        self._process = QProcess(self)
        # Error output could contain file names, so it is not kept.
        self._process.setStandardErrorFile(QProcess.nullDevice())
        self._process.readyReadStandardOutput.connect(self._read)
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_error)
        program, *arguments = worker_command()
        self._process.start(program, arguments)  # an argument list, never a shell string
        self.send(job)

    def send(self, command: dict) -> None:
        self._process.write(json.dumps(command).encode() + b"\n")

    def cancel(self) -> None:
        """Ask the worker to stop, and stop it by force if it does not."""
        if not self._cancelling:
            self._cancelling = True
            self.send({"action": "cancel"})
            QTimer.singleShot(CANCEL_GRACE_MS, self._process, self._process.kill)

    def stop_and_wait(self) -> None:
        """Used when the window closes."""
        self.cancel()
        if not self._process.waitForFinished(CANCEL_GRACE_MS):
            self._process.kill()
            self._process.waitForFinished(CANCEL_GRACE_MS)

    def _read(self) -> None:
        while self._process.canReadLine():
            event = json.loads(self._process.readLine().data())
            if event["event"] == "workspace":
                self._workspace = Path(event["path"])
                continue
            if event["event"] in ("done", "problem"):
                self._ended = True
            self.event.emit(event)

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._on_finished()

    def _on_finished(self) -> None:
        self._read()
        if self._workspace:  # left behind only if the worker was stopped by force
            files.remove_workspace(self._workspace)
        if not self._ended:
            kind = "cancelled" if self._cancelling else "unexpected"
            self.event.emit({"event": "problem", "kind": kind})
        self.finished.emit()
