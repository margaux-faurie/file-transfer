"""Real transfers between real processes, through private servers on this computer."""

import re
import subprocess
import sys
import time
from unittest.mock import Mock

import pytest
from conftest import TESTS, TIMEOUT, accept, checksum, pass_check, tree
from twisted.internet.task import Clock

from file_transfer.link import STALL_SECONDS, Progress
from file_transfer.problems import Problem
from file_transfer.receiving import _read_offer

WORMHOLE = [sys.executable, "-m", "wormhole"]


def test_send_and_receive_a_file(connect, document, inbox):
    sender, receiver = connect(document)
    pass_check(sender, receiver)
    offer = receiver.wait_for("offer")
    assert (offer["name"], offer["size"]) == (document.name, 3_000_000)
    receiver.send({"action": "accept", "folder": str(inbox), "replace": False})

    receiver.wait_for("done")
    sender.wait_for("done")
    assert sender.finish() == receiver.finish() == b""
    assert sender.process.returncode == receiver.process.returncode == 0
    assert tree(inbox) == {document.name: checksum(document)}


def test_send_and_receive_a_folder(connect, tmp_path, inbox):
    folder = tmp_path / "holiday"
    (folder / "day 1" / "empty").mkdir(parents=True)
    (folder / "day 1" / "photo.jpg").write_bytes(b"photo" * 100_000)
    (folder / "notes.txt").write_text("hello")
    sender, receiver = connect(folder)
    pass_check(sender, receiver)
    offer = receiver.wait_for("offer")
    assert (offer["name"], offer["size"], offer["file_count"]) == ("holiday", 500_005, 2)
    receiver.send({"action": "accept", "folder": str(inbox), "replace": False})
    receiver.wait_for("done")
    sender.wait_for("done")
    assert tree(inbox / "holiday") == tree(folder)
    assert [path.name for path in inbox.iterdir()] == ["holiday"]


def test_an_empty_file(connect, tmp_path, inbox):
    (tmp_path / "empty.txt").touch()
    sender, receiver = connect(tmp_path / "empty.txt")
    pass_check(sender, receiver)
    accept(receiver, inbox)
    receiver.wait_for("done")
    sender.wait_for("done")
    assert (inbox / "empty.txt").read_bytes() == b""


# The right person


def test_nothing_is_offered_until_the_check_code_matches(connect, document, inbox):
    sender, receiver = connect(document)
    check_code = receiver.wait_for("check_code")["check_code"]
    assert len(check_code.replace(" ", "")) == 64

    sender.wait_for("check_needed")
    for wrong in ("0000 " * 16, check_code[:-1], ""):
        sender.send({"action": "check", "check_code": wrong})
        sender.wait_for("check_mismatch")
    time.sleep(0.5)
    assert receiver._queue.empty()

    sender.send({"action": "check", "check_code": check_code.upper()})
    accept(receiver, inbox)
    receiver.wait_for("done")


def test_codes_have_four_words(start, document):
    code = start({"action": "send", "path": str(document)}).wait_for("code")["code"]
    assert re.fullmatch(r"\d+(-[a-z]+){4}", code)


# Working with the standard `wormhole` command


def test_send_to_the_wormhole_command(start, document, inbox):
    sender = start({"action": "send", "path": str(document)})
    code = sender.wait_for("code")["code"]
    receiver = subprocess.Popen(
        [*WORMHOLE, "receive", "--verify", "--accept-file", code],
        cwd=inbox,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    verifier = next(line for line in receiver.stderr if line.startswith("Verifier"))
    sender.wait_for("check_needed")
    sender.send({"action": "check", "check_code": verifier.split()[1]})
    sender.wait_for("done")
    receiver.communicate(timeout=TIMEOUT)
    assert checksum(inbox / document.name) == checksum(document)


@pytest.mark.parametrize("kind", ["file", "folder"])
def test_receive_from_the_wormhole_command(start, document, inbox, kind):
    path = document if kind == "file" else document.parent
    code = f"9{len(kind)}-some-words"
    sender = subprocess.Popen(
        [*WORMHOLE, "send", "--no-qr", "--hide-progress", "--code", code, path],
        stderr=subprocess.DEVNULL,
    )
    receiver = start({"action": "receive", "code": code})
    accept(receiver, inbox)
    receiver.wait_for("done")
    assert sender.wait(TIMEOUT) == 0
    assert checksum(next(inbox.rglob("*.bin"))) == checksum(document)


# When something goes wrong


def problem(worker) -> str:
    return worker.wait_for("problem")["kind"]


def test_wrong_code(start, document):
    sender = start({"action": "send", "path": str(document)})
    number = sender.wait_for("code")["code"].split("-")[0]
    receiver = start({"action": "receive", "code": f"{number}-not-the-right-words"})
    assert problem(receiver) == "wrong_code"
    assert problem(sender) == "wrong_code"


@pytest.mark.parametrize("code", ["hello", "7", "guitar-sunset"])
def test_text_that_is_not_a_code(start, code):
    assert problem(start({"action": "receive", "code": code})) == "bad_code"


def test_the_other_person_is_offline(start):
    receiver = start({"action": "receive", "code": "987-nobody-here", "peer_missing_seconds": 1})
    receiver.wait_for("peer_missing")
    receiver.send({"action": "cancel"})
    assert problem(receiver) == "cancelled"


def test_the_server_is_unreachable(start, document):
    sender = start(
        {"action": "send", "path": str(document)}, WORMHOLE_RELAY_URL="ws://127.0.0.1:1/v1"
    )
    assert problem(sender) == "server_unreachable"


def test_declining(connect, document):
    sender, receiver = connect(document)
    pass_check(sender, receiver)
    receiver.wait_for("offer")
    receiver.send({"action": "decline"})
    assert problem(sender) == "declined"


def test_the_sender_cancels_while_the_receiver_decides(connect, document):
    sender, receiver = connect(document)
    pass_check(sender, receiver)
    receiver.wait_for("offer")
    sender.send({"action": "cancel"})
    assert problem(receiver) == "peer_cancelled"
    assert problem(sender) == "cancelled"


@pytest.fixture
def large_file(tmp_path):
    path = tmp_path / "large.bin"
    with open(path, "wb") as file:
        file.truncate(4_000_000_000)  # takes no real space on most disks
    return path


@pytest.mark.parametrize("who", ["sender", "receiver"])
@pytest.mark.parametrize("how", ["lost", "cancelled"])
def test_a_transfer_that_stops_midway_leaves_nothing_behind(connect, large_file, inbox, who, how):
    sender, receiver = connect(large_file)
    pass_check(sender, receiver)
    accept(receiver, inbox)
    receiver.wait_for("progress")
    receiver.wait_for("progress")
    stopping, other = (sender, receiver) if who == "sender" else (receiver, sender)
    if how == "lost":
        stopping.process.kill()
    else:
        stopping.send({"action": "cancel"})
        assert problem(stopping) == "cancelled"
    assert problem(other) == "interrupted"
    stopping.finish()
    other.finish()
    if (who, how) != ("receiver", "lost"):  # then the window cleans up; see test_window.py
        assert list(inbox.iterdir()) == []


def test_a_file_that_shrinks_while_waiting(connect, document, inbox):
    sender, receiver = connect(document)
    document.write_bytes(b"short")
    pass_check(sender, receiver)
    accept(receiver, inbox)
    assert problem(sender) == "changed"
    assert problem(receiver) == "interrupted"
    receiver.finish()
    assert list(inbox.iterdir()) == []


def test_giving_up_when_nothing_moves():
    clock, pipe = Clock(), Mock()
    progress = Progress(clock, pipe, 100, Mock())
    clock.advance(STALL_SECONDS - 1)
    progress.add(10)
    clock.advance(STALL_SECONDS - 1)
    pipe.transport.abortConnection.assert_not_called()
    clock.advance(1)
    pipe.transport.abortConnection.assert_called_once()


@pytest.mark.parametrize(
    "offer",
    [
        {},
        {"file": {"filename": "a"}},
        {"file": {"filename": "a", "filesize": -1}},
        {"file": {"filename": "a", "filesize": "10"}},
        {"file": {"filename": 5, "filesize": 10}},
        {"directory": {"mode": "tar", "dirname": "a", "zipsize": 1, "numbytes": 1, "numfiles": 1}},
    ],
)
def test_malformed_offers_are_refused(offer):
    with pytest.raises(Problem, match="unknown_offer"):
        _read_offer(offer)


def test_the_offer_shows_and_uses_the_safe_name():
    name, *_ = _read_offer({"file": {"filename": "../../.bashrc", "filesize": 1}})
    assert name == ".bashrc"


def test_existing_files_are_not_touched(connect, document, inbox):
    (inbox / document.name).write_text("mine")
    (inbox / (document.name + ".tmp")).write_text("mine too")
    sender, receiver = connect(document)
    pass_check(sender, receiver)
    accept(receiver, inbox)
    saved = receiver.wait_for("done")["path"]
    assert saved.endswith("(2).bin")
    assert (inbox / document.name).read_text() == "mine"
    assert (inbox / (document.name + ".tmp")).read_text() == "mine too"


# Privacy


@pytest.mark.skipif(sys.platform != "linux", reason="reads the command line from /proc")
def test_codes_and_names_are_not_on_the_command_line(connect, document):
    sender, receiver = connect(document)
    code = sender.events[-1]["code"]
    for worker in (sender, receiver):
        with open(f"/proc/{worker.process.pid}/cmdline") as file:
            command_line = file.read()
        assert code not in command_line
        assert document.name not in command_line


def test_only_magic_wormhole_servers_and_the_peer_are_contacted(
    connect, document, inbox, tmp_path, servers
):
    audit = tmp_path / "audit.txt"
    sender, receiver = connect(
        document, command=[sys.executable, TESTS / "audited_worker.py"], AUDIT_FILE=str(audit)
    )
    pass_check(sender, receiver)
    accept(receiver, inbox)
    receiver.wait_for("done")
    sender.wait_for("done")
    sender.finish()
    receiver.finish()

    from wormhole.ipaddrs import find_addresses

    own_addresses = {*find_addresses(), "127.0.0.1"}
    lines = [line.split() for line in audit.read_text().splitlines()]
    connections = {(host, port) for kind, host, port in lines if kind == "connect"}
    assert ("127.0.0.1", str(servers["mailbox"])) in connections
    assert {host for host, _ in connections} <= own_addresses
    assert {host for kind, host, _ in lines if kind == "lookup"} <= own_addresses
