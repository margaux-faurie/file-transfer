"""Runs a worker while writing every network address it uses to the file AUDIT_FILE."""

import os
import sys

from file_transfer import worker

audit_file = open(os.environ["AUDIT_FILE"], "a", buffering=1)  # noqa: SIM115


def audit(event: str, arguments: tuple) -> None:
    if event == "socket.connect":
        host, port = arguments[1][:2]
        audit_file.write(f"connect {host} {port}\n")
    elif event == "socket.getaddrinfo":
        audit_file.write(f"lookup {arguments[0]} {arguments[1]}\n")


sys.addaudithook(audit)
sys.exit(worker.main())
