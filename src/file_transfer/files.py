"""Everything that touches the disk: safe names, saving without overwriting, folders."""

import ctypes
import errno
import os
import shutil
import sys
import tempfile
import time
import unicodedata
import zipfile
from pathlib import Path

from file_transfer.problems import Problem

WORKSPACE_PREFIX = ".file-transfer-"
MAX_NAME_BYTES = 200

# Windows treats these names as devices, whatever the extension.
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{d}{n}" for d in ("COM", "LPT") for n in range(1, 10)}


def safe_name(name: str) -> str:
    """Turn a name chosen by the other person into one that is safe on every system.

    Only the last part of a path is kept. Invisible characters are removed because they
    can disguise a file type (for example, show a program as a text file).
    """
    name = name.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    # Categories starting with "C" are control, invisible and invalid characters.
    name = "".join(c for c in name if not unicodedata.category(c).startswith("C"))
    name = "".join("_" if c in '<>:"|?*' else c for c in name).strip().rstrip(". ")
    if name.split(".")[0].strip().upper() in _RESERVED:
        name = "_" + name
    return _shorten(name) or "received file"


def _shorten(name: str) -> str:
    """Keep the name within what disks accept, without losing the extension."""
    if len(name.encode()) <= MAX_NAME_BYTES:
        return name
    stem, suffix = os.path.splitext(name)
    if len(suffix.encode()) > 20:
        stem, suffix = name, ""
    room = MAX_NAME_BYTES - len(suffix.encode())
    return stem.encode()[:room].decode(errors="ignore") + suffix


def conflict(folder: Path, name: str, is_folder: bool) -> str:
    """Say what is in the way of `name`: "none", "file" (replaceable) or "other"."""
    target = folder / name
    if not os.path.lexists(target):
        return "none"
    if not is_folder and target.is_file() and not target.is_symlink():
        return "file"
    return "other"


def make_workspace(folder: Path) -> Path:
    """Make a private temporary folder next to the destination, for unfinished data."""
    return Path(tempfile.mkdtemp(prefix=WORKSPACE_PREFIX, dir=folder))


def remove_workspace(workspace: Path) -> None:
    if workspace.name.startswith(WORKSPACE_PREFIX):
        shutil.rmtree(workspace, ignore_errors=True)


def save(finished: Path, folder: Path, name: str, replace: bool) -> Path:
    """Move a finished file or folder into place and return where it went.

    An existing file is only replaced when `replace` is true. Otherwise a free name is
    used, such as "photo (2).jpg".
    """
    if replace and conflict(folder, name, finished.is_dir()) == "file":
        target = folder / name
        os.replace(finished, target)
        return target

    target = _reserve(folder, name, finished.is_dir())
    try:
        if finished.is_dir():
            for child in finished.iterdir():
                os.replace(child, target / child.name)
        else:
            os.replace(finished, target)
    except OSError:
        if target.is_file() and target.stat().st_size == 0:
            target.unlink()
        raise
    return target


def _reserve(folder: Path, name: str, is_folder: bool) -> Path:
    """Create an empty file or folder under the first free name.

    Creating it in one step means that nothing else can take the name in between.
    """
    stem, suffix = (name, "") if is_folder else os.path.splitext(name)
    for number in range(1, 10_000):
        target = folder / (name if number == 1 else f"{stem} ({number}){suffix}")
        if os.path.lexists(target):
            continue
        try:
            target.mkdir() if is_folder else target.touch(exist_ok=False)
            return target
        except FileExistsError:
            continue
    raise OSError(errno.EEXIST, "no free name")


def mark_as_downloaded(path: Path) -> None:
    """Mark received files the way browsers do, so that the system can warn before opening them.

    Disks that cannot store the mark, such as most USB sticks, are left without it.
    """
    for file in path.rglob("*") if path.is_dir() else [path]:
        if file.is_dir():
            continue
        if sys.platform == "win32":
            try:
                Path(f"{file}:Zone.Identifier").write_text("[ZoneTransfer]\nZoneId=3\n")
            except OSError:
                pass
        elif sys.platform == "darwin":
            name, value = (
                b"com.apple.quarantine",
                f"0081;{int(time.time()):x};File Transfer;".encode(),
            )
            ctypes.CDLL(None).setxattr(
                os.fsencode(file), name, value, ctypes.c_size_t(len(value)), ctypes.c_uint32(0), 0
            )


def unpack(archive, destination: Path, expected_bytes: int) -> None:
    """Unpack a received zip into a new folder, refusing anything suspicious."""
    destination.mkdir()
    with zipfile.ZipFile(archive) as zipped:
        entries = zipped.infolist()
        # The user agreed to a size. A zip that grows beyond it could fill the disk.
        if sum(entry.file_size for entry in entries) > expected_bytes:
            raise Problem("unsafe_folder")
        for entry in entries:
            target = destination.joinpath(*_safe_parts(entry.filename))
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with zipped.open(entry) as source, open(target, "xb") as output:
                    shutil.copyfileobj(source, output, 1024 * 1024)
            except FileExistsError:
                raise Problem("unsafe_folder") from None
            # Keep "executable" for scripts, but never special or shared-write permissions.
            permissions = (entry.external_attr >> 16) & 0o755
            if permissions:
                target.chmod(permissions | 0o600)


def _safe_parts(path: str) -> list[str]:
    parts = [part for part in path.rstrip("/").split("/") if part != "."]
    if "\\" in path or any(part in ("", "..") for part in parts):
        raise Problem("unsafe_folder")
    return [safe_name(part) for part in parts]
