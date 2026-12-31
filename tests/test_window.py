"""The real window and real workers, without a screen."""

import sys

import pytest
from conftest import checksum
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent, QGuiApplication
from PySide6.QtWidgets import QMessageBox

from file_transfer import window, worker_process
from file_transfer.problems import MESSAGES
from file_transfer.window import Window

WAIT = 40_000


@pytest.fixture
def app(qtbot, inbox):
    window = Window()
    qtbot.addWidget(window)
    window.receive_tab.folder = str(inbox)
    window.show()
    yield window
    for tab in (window.send_tab, window.receive_tab):
        if tab.worker:
            tab.worker.stop_and_wait()


def drop(area, *paths):
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
    area.dropEvent(
        QDropEvent(
            QPointF(5, 5),
            Qt.DropAction.CopyAction,
            data,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )


def click(qtbot, button):
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)


def step(qtbot, widget):
    qtbot.waitUntil(lambda: not widget.isHidden(), timeout=WAIT)


def connect(qtbot, app, document):
    """Go through the window up to the offer, using the Copy buttons."""
    send, receive = app.send_tab, app.receive_tab
    drop(send.drop_area, document)
    step(qtbot, send.code_box)
    click(qtbot, send.code_box.copy)
    receive.code_input.setText(QGuiApplication.clipboard().text())
    receive.receive()
    step(qtbot, receive.check_box)
    step(qtbot, send.check_step)
    receive.check_box.copy.click()
    send.check_input.setText(QGuiApplication.clipboard().text())
    click(qtbot, send.check_button)
    step(qtbot, receive.offer_step)


def wait_for_end(qtbot, app):
    tabs = (app.send_tab, app.receive_tab)
    qtbot.waitUntil(lambda: not any(tab.worker for tab in tabs), timeout=WAIT)


def test_a_whole_transfer(qtbot, app, document, inbox):
    connect(qtbot, app, document)
    assert document.name in app.receive_tab.offer_text.text()
    app.receive_tab.accept_button.click()
    wait_for_end(qtbot, app)
    assert checksum(inbox / document.name) == checksum(document)
    assert "arrived complete" in app.send_tab.status.text()
    assert "is complete" in app.receive_tab.status.text()
    assert QGuiApplication.clipboard().text() == ""
    assert app.send_tab.drop_area.isVisibleTo(app.send_tab)


def test_dropping_several_files_is_refused(app, document):
    drop(app.send_tab.drop_area, document, document)
    assert app.send_tab.worker is None
    assert "one file or folder at a time" in app.send_tab.status.text()


def test_a_wrong_check_code_sends_nothing(qtbot, app, document):
    send = app.send_tab
    drop(send.drop_area, document)
    step(qtbot, send.code_box)
    app.receive_tab.code_input.setText(send.code_box.code.text())
    app.receive_tab.receive()
    step(qtbot, send.check_step)
    send.check_input.setText("1234")
    click(qtbot, send.check_button)
    qtbot.waitUntil(lambda: "does not match" in send.status.text(), timeout=WAIT)
    assert app.receive_tab.offer_step.isHidden()
    click(qtbot, send.cancel_button)
    wait_for_end(qtbot, app)
    assert app.receive_tab.status.text() == MESSAGES["peer_cancelled"]


@pytest.mark.parametrize(
    ("choice", "old_content_kept", "count"), [("Keep both", True, 2), ("Replace", False, 1)]
)
def test_a_name_conflict_is_the_users_choice(
    qtbot, app, document, inbox, monkeypatch, choice, old_content_kept, count
):
    old = inbox / document.name
    old.write_text("old")

    def choose(box):
        next(button for button in box.buttons() if button.text() == choice).click()

    monkeypatch.setattr(QMessageBox, "exec", choose)
    connect(qtbot, app, document)
    app.receive_tab.accept_button.click()
    wait_for_end(qtbot, app)
    assert (old.read_bytes() == b"old") is old_content_kept
    assert len(list(inbox.iterdir())) == count


def test_a_worker_that_dies_is_cleaned_up_after(qtbot, app, tmp_path, inbox):
    large = tmp_path / "large.bin"
    with open(large, "wb") as file:
        file.truncate(4_000_000_000)
    connect(qtbot, app, large)
    app.receive_tab.accept_button.click()
    qtbot.waitUntil(lambda: app.receive_tab.progress.value() > 0, timeout=WAIT)
    assert list(inbox.iterdir())
    app.receive_tab.worker._process.kill()
    wait_for_end(qtbot, app)
    assert list(inbox.iterdir()) == []
    assert app.send_tab.status.text() == MESSAGES["interrupted"]


def test_magic_wormhole_is_not_installed(qtbot, app, document, monkeypatch):
    # "-S" hides installed packages; the path still finds this app's own code.
    source = str(worker_process.files.Path(window.__file__).parents[1])
    program = f"import sys; sys.path.insert(0, {source!r}); from file_transfer import worker"
    command = [sys.executable, "-S", "-c", f"{program}; sys.exit(worker.main())"]
    monkeypatch.setattr(worker_process, "worker_command", lambda: command)
    drop(app.send_tab.drop_area, document)
    wait_for_end(qtbot, app)
    assert app.send_tab.status.text() == MESSAGES["not_installed"]


def test_every_problem_has_a_message():
    import re

    source = "".join(
        path.read_text("utf-8")
        for path in worker_process.files.Path(window.__file__).parent.glob("*.py")
    )
    kinds = set(re.findall(r'Problem\("(\w+)"\)', source))
    assert kinds
    assert kinds <= set(MESSAGES)
