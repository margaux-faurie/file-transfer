"""One transfer, in its own process.

The window writes one JSON object per line to this process and reads one per line back.
Codes and file names only travel through that private pipe: never on a command line,
where other programs could see them, and never in a log.
"""

import json
import os
import threading

from file_transfer.problems import Problem

MINIMUM_VERSION = (0, 25)


def report(event: str, **details) -> None:
    data = json.dumps({"event": event, **details}).encode() + b"\n"
    while data:
        data = data[os.write(1, data) :]


def check_magic_wormhole() -> None:
    try:
        import wormhole
    except ImportError:
        raise Problem("not_installed") from None
    major, minor = wormhole.__version__.split(".")[:2]
    if (int(major), int(minor)) < MINIMUM_VERSION:
        raise Problem("too_old")


def main() -> int:
    try:
        check_magic_wormhole()
    except Problem as problem:
        report("problem", kind=problem.kind)
        return 1

    from twisted.internet import reactor

    transfer = Transfer(reactor)
    threading.Thread(target=_read_commands, args=(reactor, transfer), daemon=True).start()
    reactor.run()
    return 0 if transfer.succeeded else 1


def _read_commands(reactor, transfer) -> None:
    """Runs in a thread, because reading a pipe blocks. The end of the pipe means the
    window is gone, so the transfer stops too."""
    waiting = b""
    while data := os.read(0, 65536):
        *lines, waiting = (waiting + data).split(b"\n")
        for line in lines:
            reactor.callFromThread(transfer.handle, json.loads(line))
    reactor.callFromThread(transfer.handle, {"action": "cancel"})


class User:
    """Lets a transfer wait for an answer from the person at the window."""

    def __init__(self):
        self._question = None
        self._actions = ()
        self._problem = None

    def answer(self, *actions: str):
        from twisted.internet.defer import Deferred, fail

        if self._problem:
            return fail(self._problem)
        self._actions = actions
        self._question = Deferred()
        return self._question

    def give(self, command: dict) -> None:
        if self._question and command["action"] in self._actions:
            question, self._question = self._question, None
            question.callback(command)

    def interrupt(self, problem: Problem) -> None:
        """The other person stopped, so the question no longer matters."""
        self._problem = problem
        if self._question:
            question, self._question = self._question, None
            question.errback(problem)


class Transfer:
    def __init__(self, reactor):
        self._reactor = reactor
        self._user = User()
        self._running = None
        self._cancelled = False
        self.succeeded = False

    def handle(self, command: dict) -> None:
        from twisted.internet.defer import Deferred

        if command["action"] == "cancel":
            self._cancelled = True
            if self._running:
                self._running.cancel()
            else:
                self._reactor.stop()
        elif self._running:
            self._user.give(command)
        else:
            self._running = Deferred.fromCoroutine(self._run(command))

    async def _run(self, job: dict) -> None:
        from file_transfer.link import Link, problem_from
        from file_transfer.receiving import receive
        from file_transfer.sending import send

        steps = {"send": send, "receive": receive}[job["action"]]
        link = Link(self._reactor, self._user.interrupt)
        problem = None
        try:
            await steps(job, link, self._user, report, self._reactor)
            self.succeeded = True
        except Exception as error:
            problem = Problem("cancelled") if self._cancelled else problem_from(error)
            report("problem", kind=problem.kind)
        await link.close(problem)
        self._reactor.stop()
