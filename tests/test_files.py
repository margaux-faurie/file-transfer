import io
import subprocess
import sys
import zipfile

import pytest

from file_transfer import files
from file_transfer.problems import Problem


@pytest.mark.parametrize(
    ("received", "expected"),
    [
        ("photo.jpg", "photo.jpg"),
        ("été 2026.pdf", "été 2026.pdf"),
        ("../../.ssh/authorized_keys", "authorized_keys"),
        ("C:\\Windows\\system.ini", "system.ini"),
        ("/etc/passwd", "passwd"),
        ("..", "received file"),
        ("", "received file"),
        ("a\x00b\nc.txt", "abc.txt"),
        ("invoice\u202efdp.exe", "invoicefdp.exe"),
        ("file.txt:hidden", "file.txt_hidden"),
        ("CON.txt", "_CON.txt"),
        ("name. . ", "name"),
    ],
)
def test_received_names_are_made_safe(received, expected):
    assert files.safe_name(received) == expected


def test_long_names_keep_their_extension():
    name = files.safe_name("é" * 500 + ".jpg")
    assert name.endswith("é.jpg")
    assert len(name.encode()) <= files.MAX_NAME_BYTES


def save(folder, name, replace=False):
    workspace = files.make_workspace(folder)
    (workspace / "data").write_text("new")
    saved = files.save(workspace / "data", folder, name, replace)
    files.remove_workspace(workspace)
    return saved


def test_an_existing_file_is_kept_by_default(tmp_path):
    (tmp_path / "a.txt").write_text("old")
    assert save(tmp_path, "a.txt").name == "a (2).txt"
    assert save(tmp_path, "a.txt").name == "a (3).txt"
    assert (tmp_path / "a.txt").read_text() == "old"


def test_an_existing_file_is_replaced_only_on_request(tmp_path):
    (tmp_path / "a.txt").write_text("old")
    assert save(tmp_path, "a.txt", replace=True).read_text() == "new"
    assert [path.name for path in tmp_path.iterdir()] == ["a.txt"]


def test_a_folder_is_never_replaced(tmp_path):
    (tmp_path / "a.txt").mkdir()
    assert files.conflict(tmp_path, "a.txt", is_folder=False) == "other"
    assert save(tmp_path, "a.txt", replace=True).name == "a (2).txt"


def make_zip(*names) -> io.BytesIO:
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zipped:
        for name in names:
            zipped.writestr(name, "content")
    return archive


@pytest.mark.parametrize(
    "names",
    [
        ["../escape.txt"],
        ["/absolute.txt"],
        ["fine/../../escape.txt"],
        ["same.txt", "same.txt."],  # the same file on Windows
    ],
)
def test_unsafe_folders_are_refused(tmp_path, names):
    with pytest.raises(Problem, match="unsafe_folder"):
        files.unpack(make_zip(*names), tmp_path / "out", expected_bytes=1000)
    assert [path.name for path in tmp_path.iterdir()] == ["out"]


def test_a_folder_larger_than_announced_is_refused(tmp_path):
    with pytest.raises(Problem, match="unsafe_folder"):
        files.unpack(make_zip("a.txt"), tmp_path / "out", expected_bytes=3)


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="Linux has no such mark")
def test_saved_files_are_marked_as_downloaded(tmp_path):
    workspace = files.make_workspace(tmp_path)
    (workspace / "data").write_text("new")
    files.mark_as_downloaded(workspace / "data")
    saved = files.save(workspace / "data", tmp_path, "a.txt", replace=False)
    if sys.platform == "win32":
        assert "ZoneId=3" in open(f"{saved}:Zone.Identifier").read()
    else:
        command = ["/usr/bin/xattr", "-p", "com.apple.quarantine", saved]
        assert b"File Transfer" in subprocess.run(command, capture_output=True, check=True).stdout
