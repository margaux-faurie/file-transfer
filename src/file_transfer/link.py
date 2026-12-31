"""The encrypted link to the other person. All cryptography is done by magic-wormhole.

The messages follow magic-wormhole's documented file transfer protocol, so the other
person can use this app or the standard `wormhole` command:
https://magic-wormhole.readthedocs.io/en/latest/file-transfer-protocol.html
"""

import json
import os
import re

import wormhole
from twisted.internet.defer import Deferred, DeferredQueue
from wormhole import errors
from wormhole.cli import public_relay
from wormhole.transit import TransitReceiver, TransitSender

from file_transfer.problems import Problem

APP_ID = "lothar.com/wormhole/text-or-file-xfer"

# magic-wormhole uses 2 words by default: a 1 in 65,536 chance of a lucky guess.
# With 4 words it is 1 in 4 billion.
CODE_WORDS = 4
CODE_PATTERN = re.compile(r"\d+-\S+")

STALL_SECONDS = 60

# What each side tells the other when it stops. The first text is the one that the
# standard `wormhole` command uses.
_TEXT_FOR_PEER = {
    "declined": "transfer rejected",
    "cancelled": "transfer cancelled",
}
_PROBLEM_FROM_PEER = {
    "transfer rejected": "declined",
    "transfer cancelled": "peer_cancelled",
}


def clean_code(text: str) -> str:
    """Accept a code pasted with spaces around it, or typed with spaces between words."""
    code = "-".join(text.split())
    if not CODE_PATTERN.fullmatch(code):
        raise Problem("bad_code")
    return code


def same_check_code(typed: str, check_code: str) -> bool:
    """Compare every character, ignoring spaces, capitals and a final full stop."""
    return "".join(typed.split()).rstrip(".").lower() == "".join(check_code.split())


def problem_from(error: BaseException) -> Problem:
    """Translate an error from magic-wormhole into one the user can act on."""
    match error:
        case Problem():
            return error
        case errors.WrongPasswordError():
            return Problem("wrong_code")
        case errors.KeyFormatError():
            return Problem("bad_code")
        case errors.ServerConnectionError():
            return Problem("server_unreachable")
        case errors.ServerError() if "crowded" in str(error):
            return Problem("crowded")
        case errors.ServerError() | errors.WelcomeError():
            return Problem("server_refused")
        case _:
            return Problem("unexpected")


class Link:
    def __init__(self, reactor, on_peer_problem):
        # These two variables are the ones the `wormhole` command reads, for people who
        # run their own servers.
        mailbox = os.environ.get("WORMHOLE_RELAY_URL") or public_relay.MAILBOX_RELAY
        self._relay = os.environ.get("WORMHOLE_TRANSIT_HELPER") or public_relay.TRANSIT_RELAY
        self._reactor = reactor
        self._on_peer_problem = on_peer_problem
        self._inbox = DeferredQueue()
        self._connected = False
        self._transit = None
        self._wormhole = wormhole.create(APP_ID, mailbox, reactor)

    async def create_code(self) -> str:
        await self._wormhole.get_welcome()
        self._wormhole.allocate_code(CODE_WORDS)
        return await self._wormhole.get_code()

    async def use_code(self, code: str) -> None:
        self._wormhole.set_code(code)
        await self._wormhole.get_welcome()

    async def wait_for_peer(self) -> str:
        """Wait until the other person uses the same code, and return the check code.

        The check code is magic-wormhole's "verifier": both sides have the same one only if
        nobody sits in between. Do not shorten it. Someone who learned the code could try
        key exchanges until a short check code matched, in seconds for 6 digits.
        """
        verifier = await self._wormhole.get_verifier()
        self._connected = True
        Deferred.fromCoroutine(self._read_messages())
        text = verifier.hex()
        return " ".join(text[i : i + 4] for i in range(0, len(text), 4))

    async def _read_messages(self) -> None:
        while True:
            try:
                message = json.loads(await self._wormhole.get_message())
                if not isinstance(message, dict):
                    raise Problem("unknown_offer")
                if "error" in message:
                    kind = _PROBLEM_FROM_PEER.get(str(message["error"]), "peer_failed")
                    raise Problem(kind)
            except errors.WormholeClosed:
                return
            except Exception as error:
                problem = problem_from(error)
                self._inbox.put(problem)
                self._on_peer_problem(problem)
                return
            self._inbox.put(message)

    async def receive(self) -> dict:
        message = await self._inbox.get()
        if isinstance(message, Problem):
            raise message
        return message

    def send(self, message: dict) -> None:
        self._wormhole.send_message(json.dumps(message).encode())

    # The file itself goes through a second encrypted connection, called "transit":
    # directly between the two computers when possible, otherwise through a relay.

    async def offer_transit(self, sending: bool) -> None:
        self._transit = (TransitSender if sending else TransitReceiver)(
            self._relay, reactor=self._reactor
        )
        key = self._wormhole.derive_key(APP_ID + "/transit-key", self._transit.TRANSIT_KEY_LENGTH)
        self._transit.set_transit_key(key)
        self.send(
            {
                "transit": {
                    "abilities-v1": self._transit.get_connection_abilities(),
                    "hints-v1": await self._transit.get_connection_hints(),
                }
            }
        )

    async def connect_transit(self, peer_transit: dict):
        try:
            self._transit.add_connection_hints(peer_transit.get("hints-v1", []))
            return await self._transit.connect()
        except Exception:
            raise Problem("cannot_connect") from None

    async def close(self, problem: Problem | None) -> None:
        """Close the link, telling the other person why if something went wrong."""
        try:
            if problem and self._connected:
                self.send({"error": _TEXT_FOR_PEER.get(problem.kind, "transfer failed")})
            await self._wormhole.close().addTimeout(2, self._reactor)
        except Exception:  # noqa: S110 - the transfer is over; its own result matters more
            pass


class Progress:
    """Count bytes, report them a few times per second, and give up when nothing moves."""

    def __init__(self, reactor, pipe, total: int, report):
        self._reactor = reactor
        self._pipe = pipe
        self._report = report
        self._last_report = 0.0
        self.done = 0
        self.total = total
        self._stall = reactor.callLater(STALL_SECONDS, self._give_up)
        report("progress", done=0, total=total)

    def add(self, count: int) -> None:
        self.done += count
        self._stall.reset(STALL_SECONDS)
        now = self._reactor.seconds()
        if self.done >= self.total or now - self._last_report > 0.1:
            self._last_report = now
            self._report("progress", done=self.done, total=self.total)

    def _give_up(self) -> None:
        self._pipe.transport.abortConnection()

    def stop(self) -> None:
        if self._stall.active():
            self._stall.cancel()
