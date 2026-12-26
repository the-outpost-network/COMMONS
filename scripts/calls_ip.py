#!/usr/bin/env python3
"""Print the address phones send a call's video to: where COMMONS_MATRIX_HOST points.

COMMONS_MATRIX_HOST=matrix.example.org .venv/bin/python scripts/calls_ip.py
"""

import os
import socket
import sys


def calls_ip(host: str) -> str:
    try:
        return socket.gethostbyname(host)
    except OSError:
        print(
            f"warning: {host} has no address right now, so calls only work on this machine; "
            "run make up again once it has one",
            file=sys.stderr,
        )
        return "127.0.0.1"


if __name__ == "__main__":
    print(calls_ip(os.environ.get("COMMONS_MATRIX_HOST", "matrix.localhost")))
