"""Send one file or folder."""

import hashlib
import json
import os
from pathlib import Path

from iterableio import open_iterable
from twisted.protocols.basic import FileSender
from zipstream.ng import ZipStream

from file_transfer.link import Link, Progress, same_check_code
from file_transfer.problems import Problem

# The other computer may still be unpacking a large folder.
CONFIRMATION_SECONDS = 600


async def send(job: dict, link: Link, user, report, reactor) -> None:
    offer, source, size = _prepare(Path(job["path"]), report)
    try:
        report("code", code=await link.create_code())
        check_code = await link.wait_for_peer()

        # Nothing about the file, not even its name, leaves before the check code matches.
        report("check_needed")
        while not same_check_code((await user.answer("check"))["check_code"], check_code):
            report("check_mismatch")

        await link.offer_transit(sending=True)
        link.send({"offer": offer})
        report("waiting_for_answer")

        peer_transit = await _wait_for_acceptance(link)
        pipe = await link.connect_transit(peer_transit)
        await _send_bytes(source, size, pipe, report, reactor)
    finally:
        source.close()
    report("done")


def _prepare(path: Path, report):
    """Return the offer to make, something to read the bytes from, and their number."""
    try:
        if path.is_dir():
            zipped, count, total = _zip(path, report)
            size = len(zipped)
            offer = {
                "directory": {
                    "mode": "zipfile/deflated",
                    "dirname": path.resolve().name or "files",
                    "zipsize": size,
                    "numbytes": total,
                    "numfiles": count,
                }
            }
            return offer, open_iterable(zipped, "rb"), size
        source = open(path, "rb")
        size = os.fstat(source.fileno()).st_size
        return {"file": {"filename": path.name, "filesize": size}}, source, size
    except OSError:
        raise Problem("cannot_read") from None


def _zip(folder: Path, report) -> tuple[ZipStream, int, int]:
    """Describe the folder as a zip that is produced while it is being sent."""
    zipped = ZipStream(sized=True)
    count = total = skipped = 0

    def fail(error: OSError):
        raise error

    for current, folders, names in os.walk(folder, onerror=fail):
        for name in sorted(folders):
            path = Path(current, name)
            if path.is_symlink():  # os.walk does not follow links to other folders
                skipped += 1
            else:
                zipped.add_path(path, arcname=str(path.relative_to(folder)), recurse=False)
        for name in sorted(names):
            path = Path(current, name)
            if not path.is_file() or not os.access(path, os.R_OK):
                raise PermissionError
            zipped.add_path(path, arcname=str(path.relative_to(folder)), recurse=False)
            count += 1
            total += path.stat().st_size
    if skipped:
        report("skipped_links", count=skipped)
    return zipped, count, total


async def _wait_for_acceptance(link: Link) -> dict:
    peer_transit = None
    accepted = False
    while not (accepted and peer_transit is not None):
        message = await link.receive()
        peer_transit = message.get("transit", peer_transit)
        if "answer" in message:
            if message["answer"].get("file_ack") != "ok":
                raise Problem("declined")
            accepted = True
    return peer_transit


class _Reader:
    """Read exactly the promised number of bytes, even if the file changes meanwhile."""

    def __init__(self, source, size: int):
        self._source = source
        self._left = size
        self.failed = False

    def read(self, count: int) -> bytes:
        if self._left == 0:
            return b""
        try:
            data = self._source.read(min(count, self._left))
        except Exception:
            data = b""
        if not data:
            self.failed = True
        self._left -= len(data)
        return data


async def _send_bytes(source, size: int, pipe, report, reactor) -> None:
    digest = hashlib.sha256()
    reader = _Reader(source, size)
    progress = Progress(reactor, pipe, size, report)

    def count(data: bytes) -> bytes:
        digest.update(data)
        progress.add(len(data))
        return data

    try:
        if size:
            await FileSender().beginFileTransfer(reader, pipe, transform=count)
    except Exception:
        raise Problem("interrupted") from None
    finally:
        progress.stop()
    if reader.failed:
        pipe.close()
        raise Problem("changed")

    report("confirming")
    try:
        answer = await pipe.receive_record().addTimeout(CONFIRMATION_SECONDS, reactor)
        pipe.close()
        answer = json.loads(answer)
    except Exception:
        raise Problem("interrupted") from None
    if answer.get("ack") != "ok":
        raise Problem("peer_failed")
    if answer.get("sha256", digest.hexdigest()) != digest.hexdigest():
        raise Problem("corrupted")
