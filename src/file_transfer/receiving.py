"""Receive one file or folder."""

import hashlib
import json
import shutil
from pathlib import Path

from file_transfer import files
from file_transfer.link import Link, Progress, clean_code
from file_transfer.problems import Problem

PEER_MISSING_SECONDS = 30


async def receive(job: dict, link: Link, user, report, reactor) -> None:
    code = clean_code(job["code"])
    seconds = job.get("peer_missing_seconds", PEER_MISSING_SECONDS)
    notice = reactor.callLater(seconds, report, "peer_missing")
    try:
        await link.use_code(code)
        check_code = await link.wait_for_peer()
    finally:
        if notice.active():
            notice.cancel()
    report("check_code", check_code=check_code)

    peer_transit, offer = await _wait_for_offer(link)
    name, size, unpacked_size, file_count = _read_offer(offer)
    is_folder = file_count is not None
    report("offer", name=name, size=unpacked_size, file_count=file_count)

    answer = await user.answer("accept", "decline")
    if answer["action"] == "decline":
        raise Problem("declined")
    folder = Path(answer["folder"])

    workspace = _prepare_workspace(folder, size + (unpacked_size if is_folder else 0))
    report("workspace", path=str(workspace))
    try:
        await link.offer_transit(sending=False)
        link.send({"answer": {"file_ack": "ok"}})
        pipe = await link.connect_transit(peer_transit)

        finished = workspace / "data"
        digest = await _receive_bytes(finished, size, pipe, report, reactor)
        report("saving")
        saved = _save(finished, folder, name, is_folder, unpacked_size, answer["replace"])
        pipe.send_record(json.dumps({"ack": "ok", "sha256": digest}).encode())
        pipe.close()
    finally:
        files.remove_workspace(workspace)
    report("done", path=str(saved))


async def _wait_for_offer(link: Link) -> tuple[dict, dict]:
    peer_transit = offer = None
    while offer is None or peer_transit is None:
        message = await link.receive()
        peer_transit = message.get("transit", peer_transit)
        offer = message.get("offer", offer)
        if offer and "message" in offer:
            raise Problem("text_message")
    return peer_transit, offer


def _read_offer(offer: dict) -> tuple[str, int, int, int | None]:
    """Return the safe name, bytes to receive, final size and, for a folder, its file count."""
    try:
        if "file" in offer:
            name, size = offer["file"]["filename"], offer["file"]["filesize"]
            unpacked_size, file_count = size, None
        else:
            folder = offer["directory"]
            if not folder["mode"].startswith("zipfile"):
                raise Problem("unknown_offer")
            name, size = folder["dirname"], folder["zipsize"]
            unpacked_size, file_count = folder["numbytes"], folder["numfiles"]
        numbers = [size, unpacked_size, file_count or 0]
        if not all(type(number) is int and number >= 0 for number in numbers):
            raise Problem("unknown_offer")
        return files.safe_name(name), size, unpacked_size, file_count
    except (KeyError, TypeError, AttributeError):
        raise Problem("unknown_offer") from None


def _prepare_workspace(folder: Path, needed_bytes: int) -> Path:
    try:
        if shutil.disk_usage(folder).free < needed_bytes:
            raise Problem("no_space")
        return files.make_workspace(folder)
    except OSError:
        raise Problem("cannot_save") from None


async def _receive_bytes(target: Path, size: int, pipe, report, reactor) -> str:
    digest = hashlib.sha256()
    progress = Progress(reactor, pipe, size, report)
    try:
        with open(target, "xb") as output:
            received = await pipe.writeToFile(output, size, progress.add, digest.update)
    except OSError:
        raise Problem("cannot_save") from None
    except Exception:
        raise Problem("interrupted") from None
    finally:
        progress.stop()
    if received != size:
        raise Problem("corrupted")
    return digest.hexdigest()


def _save(
    finished: Path, folder: Path, name: str, is_folder: bool, unpacked_size: int, replace: bool
) -> Path:
    try:
        if is_folder:
            unpacked = finished.with_name("unpacked")
            files.unpack(finished, unpacked, unpacked_size)
            finished = unpacked
        files.mark_as_downloaded(finished)
        return files.save(finished, folder, name, replace)
    except OSError:
        raise Problem("cannot_save") from None
    except Problem:
        raise
    except Exception:  # a damaged zip can fail in many ways
        raise Problem("unsafe_folder") from None
