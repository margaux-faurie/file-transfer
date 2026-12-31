"""Everything that can go wrong, and the sentence shown to the user for each."""

MESSAGES = {
    "bad_code": "This does not look like a code. A code is a number and words joined by "
    "dashes, such as 7-guitar-sunset.",
    "wrong_code": "Wrong code. Each code works only once, so ask for a new one and try again. "
    "If this keeps happening, someone may be trying to guess your codes.",
    "crowded": "Someone else already tried to use this code. Start again with a new code.",
    "server_unreachable": "Cannot reach the magic-wormhole server. Check your internet connection "
    "and try again.",
    "server_refused": "The magic-wormhole server refused the request. It may be busy, or "
    "magic-wormhole may need an update.",
    "cannot_connect": "The two computers could not connect to each other. The other person may "
    "have gone offline.",
    "interrupted": "Transfer interrupted. The connection was lost before the end. "
    "Start again with a new code.",
    "declined": "The other person declined the transfer.",
    "peer_cancelled": "The other person cancelled the transfer.",
    "peer_failed": "The transfer failed on the other person's computer.",
    "cancelled": "Cancelled.",
    "corrupted": "The file that arrived is not the one that was sent. It was not kept.",
    "text_message": "This code is for a text message, not a file.",
    "unknown_offer": "The other person is sending something this app does not understand.",
    "unsafe_folder": "The folder that arrived contains unsafe entries. It was not kept.",
    "no_space": "There is not enough free space in the chosen folder.",
    "cannot_read": "A file could not be read. Check that you can open everything you are sending.",
    "changed": "A file changed while it was being sent. Try again.",
    "cannot_save": "The file could not be saved in the chosen folder.",
    "not_installed": "magic-wormhole is not installed. The README explains how to install it.",
    "too_old": "The installed magic-wormhole is too old. Version 0.25.0 or later is needed.",
    "unexpected": "Something unexpected went wrong. Try again with a new code.",
}

# Shown while still waiting; the transfer goes on.
PEER_MISSING = "Still waiting. The other person is offline, or the number in the code is wrong."

CHECK_MISMATCH = (
    "This check code does not match, so nothing was sent. Check that you pasted all of it. "
    "If you did, cancel: someone else may be using your code."
)


class Problem(Exception):
    """A known problem. `kind` is a key of MESSAGES."""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind
