"""Build an app that needs no Python, for the system this runs on. The result is in dist/."""

import PyInstaller.__main__

PyInstaller.__main__.run(
    [
        "src/file_transfer/__main__.py",
        "--name=File Transfer",
        "--windowed",
        "--noconfirm",
        # autobahn, used by magic-wormhole, reads one of its own data files when it starts.
        "--collect-data=autobahn",
    ]
)
