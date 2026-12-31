import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

import pytest

TESTS = Path(__file__).parent
TIMEOUT = 40

# No screen is needed to test the window.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session", autouse=True)
def servers():
    """Point the app and the `wormhole` command at private servers."""
    process = subprocess.Popen(
        [sys.executable, TESTS / "servers.py"], stdout=subprocess.PIPE, text=True
    )
    mailbox, relay = process.stdout.readline().split()
    os.environ["WORMHOLE_RELAY_URL"] = f"ws://127.0.0.1:{mailbox}/v1"
    os.environ["WORMHOLE_TRANSIT_HELPER"] = f"tcp:127.0.0.1:{relay}"
    yield {"mailbox": int(mailbox), "relay": int(relay)}
    process.kill()
    process.wait()


def worker_command() -> list[str]:
    """The packaged app is tested with the same tests by setting PACKAGED_APP to its path."""
    if packaged := os.environ.get("PACKAGED_APP"):
        return [packaged, "--worker"]
    return [sys.executable, "-m", "file_transfer", "--worker"]


class Worker:
    """A real transfer process, driven the way the window drives it."""

    def __init__(self, command: list[str], job: dict, env: dict):
        self.output = b""
        self.events = []
        self._queue = queue.Queue()
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, **env},
        )
        threading.Thread(target=self._read, daemon=True).start()
        self.send(job)

    def _read(self):
        for line in self.process.stdout:
            self._queue.put(json.loads(line))
        self._queue.put(None)

    def send(self, command: dict):
        self.process.stdin.write(json.dumps(command).encode() + b"\n")
        self.process.stdin.flush()

    def wait_for(self, name: str) -> dict:
        while True:
            event = self._queue.get(timeout=TIMEOUT)
            assert event is not None, f"ended before {name!r}; got {self.events}"
            self.events.append(event)
            if event["event"] == name:
                return event
            assert event["event"] != "problem", f"{event} while waiting for {name!r}"

    def finish(self) -> bytes:
        """Wait for the end of the process and return its error output."""
        _, errors = self.process.communicate(timeout=TIMEOUT)
        return errors


@pytest.fixture
def start():
    workers = []

    def start_worker(job: dict, command: list[str] | None = None, **env) -> Worker:
        worker = Worker(command or worker_command(), job, env)
        workers.append(worker)
        return worker

    yield start_worker
    for worker in workers:
        if worker.process.poll() is None:
            worker.process.kill()
            worker.process.wait()


@pytest.fixture
def connect(start):
    """Start a sender and a receiver, and bring them to the point where both are connected."""

    def connect_pair(path: Path, **options) -> tuple[Worker, Worker]:
        sender = start({"action": "send", "path": str(path)}, **options)
        code = sender.wait_for("code")["code"]
        receiver = start({"action": "receive", "code": code}, **options)
        return sender, receiver

    return connect_pair


def pass_check(sender: Worker, receiver: Worker) -> None:
    check_code = receiver.wait_for("check_code")["check_code"]
    sender.wait_for("check_needed")
    sender.send({"action": "check", "check_code": check_code})


def accept(receiver: Worker, folder: Path, replace: bool = False) -> None:
    receiver.wait_for("offer")
    receiver.send({"action": "accept", "folder": str(folder), "replace": replace})


def checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree(folder: Path) -> dict[str, str | None]:
    """Every path in a folder with its checksum, to compare two folders."""
    return {
        path.relative_to(folder).as_posix(): None if path.is_dir() else checksum(path)
        for path in folder.rglob("*")
    }


@pytest.fixture
def document(tmp_path) -> Path:
    path = tmp_path / "source" / "Été & $(rm -rf) 'report'.bin"
    path.parent.mkdir()
    path.write_bytes(os.urandom(3_000_000))
    return path


@pytest.fixture
def inbox(tmp_path) -> Path:
    path = tmp_path / "inbox"
    path.mkdir()
    return path


@pytest.fixture
def large_file(tmp_path):
    """Large enough to be interrupted midway. Removed at once, to not fill the test machine."""
    path = tmp_path / "large.bin"
    with open(path, "wb") as file:
        file.truncate(2_000_000_000)
    yield path
    path.unlink()
