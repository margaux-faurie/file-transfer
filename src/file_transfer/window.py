"""The window: one tab to send, one tab to receive."""

import sys
from pathlib import Path

from PySide6.QtCore import QLocale, QStandardPaths, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from file_transfer import files
from file_transfer.problems import CHECK_MISMATCH, MESSAGES, PEER_MISSING
from file_transfer.worker_process import WorkerProcess

PROGRESS_STEPS = 1000  # Qt's progress bar cannot count beyond 2 GB, so it shows a fraction


def size_text(size: int) -> str:
    return QLocale().formattedDataSize(size)


def label(text: str = "") -> QLabel:
    """Plain text only: names from the other person must never be read as formatting."""
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    return widget


def button(text: str, action) -> QPushButton:
    widget = QPushButton(text)
    widget.clicked.connect(lambda: action())
    return widget


class CodeBox(QWidget):
    """A code in large letters with a Copy button."""

    def __init__(self, title: str, point_size: int):
        super().__init__()
        self.code = label()
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSize(point_size)
        font.setWeight(QFont.Weight.Bold)
        self.code.setFont(font)
        self.code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.copy = button("Copy", self._copy)
        row = QHBoxLayout()
        row.addWidget(self.code, 1)
        row.addWidget(self.copy)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(label(title))
        layout.addLayout(row)

    def show_code(self, code: str) -> None:
        self.code.setText(code)
        self.copy.setText("Copy")
        self.show()

    def forget(self) -> None:
        """Remove the code from the clipboard, unless something else was copied since."""
        clipboard = QGuiApplication.clipboard()
        if self.code.text() and clipboard.text() == self.code.text():
            clipboard.clear()
        self.code.clear()

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.code.text())
        self.copy.setText("Copied")


class DropArea(QFrame):
    """Accepts one file or folder, dropped or chosen."""

    chosen = Signal(str)
    refused = Signal(str)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setMinimumHeight(140)
        text = label("Drop a file or folder here")
        text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button("Choose a file…", self._choose_file))
        row.addWidget(button("Choose a folder…", self._choose_folder))
        row.addStretch()
        layout = QVBoxLayout(self)
        layout.addStretch()
        layout.addWidget(text)
        layout.addLayout(row)
        layout.addStretch()

    def _choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose a file to send")
        if path:
            self.chosen.emit(path)

    def _choose_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose a folder to send")
        if path:
            self.chosen.emit(path)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        urls = event.mimeData().urls()
        if len(urls) != 1 or not urls[0].isLocalFile():
            self.refused.emit(
                "Drop one file or folder at a time. To send several files, put them "
                "in a folder first."
            )
            return
        event.acceptProposedAction()
        self.chosen.emit(urls[0].toLocalFile())


class TransferTab(QWidget):
    """What sending and receiving have in common: status, progress bar and Cancel."""

    def __init__(self):
        super().__init__()
        self.worker: WorkerProcess | None = None
        self.status = label()
        self.progress = QProgressBar()
        self.progress.setRange(0, PROGRESS_STEPS)
        self.cancel_button = button("Cancel", self.cancel)
        self.body = QVBoxLayout()
        layout = QVBoxLayout(self)
        layout.addLayout(self.body)
        layout.addWidget(self.status)
        layout.addWidget(self.progress)
        layout.addWidget(self.cancel_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()

    def start(self, job: dict) -> None:
        self.show_step()
        self.status.setText("Connecting…")
        self.cancel_button.setEnabled(True)
        self.cancel_button.show()
        self.worker = WorkerProcess(job, self)
        self.worker.event.connect(self._on_event)
        self.worker.finished.connect(self._on_finished)

    def cancel(self) -> None:
        if self.worker:
            self.cancel_button.setEnabled(False)
            self.status.setText("Cancelling…")
            self.worker.cancel()

    def show_step(self, *widgets: QWidget) -> None:
        """Show only the parts that matter for the current step."""
        for widget in (*self.steps, self.progress):
            widget.setVisible(widget in widgets)

    def _on_event(self, event: dict) -> None:
        """Call the method named after the event, such as on_progress."""
        details = {key: value for key, value in event.items() if key != "event"}
        getattr(self, "on_" + event["event"])(**details)

    def on_progress(self, done: int, total: int) -> None:
        self.show_step(self.progress)
        self.progress.setValue(PROGRESS_STEPS * done // total if total else PROGRESS_STEPS)
        self.status.setText(f"{self.verb} {size_text(done)} of {size_text(total)}")

    def on_problem(self, kind: str) -> None:
        self.show_step(self.first_step)
        self.status.setText(MESSAGES[kind])

    def _on_finished(self) -> None:
        self.worker.deleteLater()
        self.worker = None
        self.cancel_button.hide()
        self.codes.forget()


class SendTab(TransferTab):
    verb = "Sending"

    def __init__(self):
        super().__init__()
        self.name = ""
        self.drop_area = self.first_step = DropArea()
        self.drop_area.chosen.connect(self.send)
        self.drop_area.refused.connect(self.status.setText)
        self.codes = self.code_box = CodeBox(
            "Give this code to the other person. It works once.", 16
        )

        self.check_step = QWidget()
        self.check_input = QLineEdit()
        self.check_input.setPlaceholderText("Check code from the other person")
        self.check_input.returnPressed.connect(self._check)
        self.check_button = button("Check and send", self._check)
        row = QHBoxLayout()
        row.addWidget(self.check_input, 1)
        row.addWidget(self.check_button)
        layout = QVBoxLayout(self.check_step)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(
            label(
                "Someone is connected. To be sure it is the right person, ask them for the check "
                "code on their screen. Use a call or a chat where you know it is them, and "
                "not the one where you sent the first code. Then paste it here."
            )
        )
        layout.addLayout(row)

        self.steps = (self.drop_area, self.code_box, self.check_step)
        for widget in self.steps:
            self.body.addWidget(widget)
        self.show_step(self.drop_area)
        self.cancel_button.hide()

    def send(self, path: str) -> None:
        self.name = Path(path).name
        self.start({"action": "send", "path": path})

    def _check(self) -> None:
        if self.worker and self.check_input.text().strip():
            self.check_button.setEnabled(False)
            self.worker.send({"action": "check", "check_code": self.check_input.text()})

    def on_skipped_links(self, count: int) -> None:
        QMessageBox.information(
            self, "Linked folders", f"{count} linked folder(s) inside this folder will not be sent."
        )

    def on_code(self, code: str) -> None:
        self.show_step(self.code_box)
        self.code_box.show_code(code)
        self.status.setText(f"Ready to send {self.name}. Waiting for the other person…")

    def on_check_needed(self) -> None:
        self.check_input.clear()
        self.check_button.setEnabled(True)
        self.show_step(self.check_step)
        self.status.setText("Nothing has been sent yet, not even the file name.")

    def on_check_mismatch(self) -> None:
        self.check_button.setEnabled(True)
        self.status.setText(CHECK_MISMATCH)

    def on_waiting_for_answer(self) -> None:
        self.show_step()
        self.status.setText("The check code matches. Waiting for the other person to accept…")

    def on_confirming(self) -> None:
        self.status.setText("Sent. Waiting for the other computer to confirm…")

    def on_done(self) -> None:
        self.show_step(self.drop_area)
        self.status.setText(f"{self.name} was sent and arrived complete.")


class ReceiveTab(TransferTab):
    verb = "Receiving"

    def __init__(self):
        super().__init__()
        self.offer = {}
        self.saved_path = ""
        self.folder = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation
        )

        self.code_step = self.first_step = QWidget()
        self.code_input = QLineEdit()
        self.code_input.setPlaceholderText("Code, such as 7-guitar-sunset-cobra-violin")
        self.code_input.returnPressed.connect(self.receive)
        row = QHBoxLayout(self.code_step)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.code_input, 1)
        row.addWidget(button("Receive", self.receive))

        self.codes = self.check_box = CodeBox(
            "Send this check code to the other person, on a call or in a chat where they know "
            "it is you. They need it to send the file.",
            12,
        )

        self.offer_step = QWidget()
        self.offer_text = label()
        self.folder_text = label()
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_text, 1)
        folder_row.addWidget(button("Change folder…", self._choose_folder))
        answer_row = QHBoxLayout()
        self.accept_button = button("Accept", self.accept)
        answer_row.addWidget(self.accept_button)
        answer_row.addWidget(button("Decline", self.decline))
        answer_row.addStretch()
        layout = QVBoxLayout(self.offer_step)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.offer_text)
        layout.addLayout(folder_row)
        layout.addLayout(answer_row)

        self.show_button = button("Show in folder", self._show_in_folder)

        self.steps = (self.code_step, self.check_box, self.offer_step, self.show_button)
        for widget in self.steps:
            self.body.addWidget(widget)
        self.show_step(self.code_step)
        self.cancel_button.hide()

    def receive(self) -> None:
        code = self.code_input.text()
        if code.strip() and not self.worker:
            self.code_input.clear()
            self.start({"action": "receive", "code": code})

    def on_peer_missing(self) -> None:
        self.status.setText(PEER_MISSING)

    def on_check_code(self, check_code: str) -> None:
        self.show_step(self.check_box)
        self.check_box.show_code(check_code)
        self.status.setText("Connected. Waiting for the other person to check it…")

    def on_offer(self, name: str, size: int, file_count: int | None) -> None:
        self.offer = {"name": name, "is_folder": file_count is not None}
        what = f"folder, {file_count} file(s), " if self.offer["is_folder"] else ""
        self.offer_text.setText(f"{name}\n{what}{size_text(size)}")
        self._show_folder()
        self.show_step(self.offer_step)
        self.cancel_button.hide()  # Decline does the same
        self.status.setText("Only accept files you are expecting.")

    def _show_folder(self) -> None:
        self.folder_text.setText(f"Save to: {self.folder}")

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Save to", self.folder)
        if folder:
            self.folder = folder
            self._show_folder()

    def accept(self) -> None:
        replace = self._ask_about_conflict()
        # The other person may have stopped while the question was open.
        if replace is None or not self.worker or not self.offer:
            return
        self.offer = {}
        self.show_step()
        self.cancel_button.show()
        self.status.setText("Connecting to the other computer…")
        self.worker.send({"action": "accept", "folder": self.folder, "replace": replace})

    def _ask_about_conflict(self) -> bool | None:
        """Return whether to replace an existing file, or None to go back."""
        name = self.offer["name"]
        conflict = files.conflict(Path(self.folder), name, self.offer["is_folder"])
        if conflict == "none":
            return False
        box = QMessageBox(self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setWindowTitle("Name already used")
        box.setText(f"{name} already exists in this folder.")
        box.setInformativeText("Keeping both saves the new one under another name.")
        keep_both = box.addButton("Keep both", QMessageBox.ButtonRole.AcceptRole)
        replace = None
        if conflict == "file":
            replace = box.addButton("Replace", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(keep_both)
        box.exec()
        if box.clickedButton() is keep_both:
            return False
        if replace and box.clickedButton() is replace:
            return True
        return None

    def decline(self) -> None:
        if self.worker:
            self.worker.send({"action": "decline"})

    def on_saving(self) -> None:
        self.status.setText("Saving…")

    def on_done(self, path: str) -> None:
        self.saved_path = path
        self.show_step(self.code_step, self.show_button)
        self.status.setText(f"{Path(path).name} was received and is complete.")

    def on_problem(self, kind: str) -> None:
        self.offer = {}
        super().on_problem(kind)
        if kind == "declined":
            self.status.setText("Declined. Nothing was received.")

    def _show_in_folder(self) -> None:
        # Opens the folder, never the file itself, which could be a program.
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.saved_path).parent)))


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("File Transfer")
        self.resize(560, 360)
        self.send_tab = SendTab()
        self.receive_tab = ReceiveTab()
        tabs = QTabWidget()
        tabs.addTab(self.send_tab, "Send")
        tabs.addTab(self.receive_tab, "Receive")
        self.setCentralWidget(tabs)

    def closeEvent(self, event) -> None:
        workers = [tab.worker for tab in (self.send_tab, self.receive_tab) if tab.worker]
        if workers:
            answer = QMessageBox.question(
                self, "Transfer in progress", "Closing will cancel the transfer. Close anyway?"
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        for tab in (self.send_tab, self.receive_tab):
            if tab.worker:
                tab.worker.stop_and_wait()
        event.accept()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("File Transfer")
    window = Window()
    window.show()
    return app.exec()
