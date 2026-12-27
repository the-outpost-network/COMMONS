#!/usr/bin/env python3
"""Generate the secrets for video and voice calls into secrets/matrix/.

    .venv/bin/python scripts/call_secrets.py

Writes (mode 0600, keeps what exists, never prints secret values):
  livekit_key        LiveKit's API key, shared with call-access
  call_access.yaml   call-access' registration at Synapse. Its as_token could act as any
                     member on the Matrix server: only Synapse and call-access read it.
"""

import secrets
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.synapse_trial_init import OUT, write_private


def livekit_key() -> str:
    # "commons" is the key's name, as in LIVEKIT_CONFIG in docker-compose.yml.
    return f"commons: {secrets.token_hex(32)}\n"


def call_access() -> str:
    return yaml.safe_dump(
        {
            "id": "call-access",
            "as_token": secrets.token_hex(32),
            "hs_token": secrets.token_hex(32),
            "sender_localpart": "_call_access",
            "namespaces": {"users": [{"exclusive": False, "regex": ".*"}]},
            "url": None,
            "io.element.msc4502.scopes": ["urn:matrix:client:io.element.msc4502:rooms:is_joined"],
            "io.element.msc4512.proxy_prefix": "rtc/livekit",
            "io.element.msc4512.proxy_url": "http://call-access:8080",
        },
        sort_keys=False,
    )


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name, content in (("livekit_key", livekit_key), ("call_access.yaml", call_access)):
        if (OUT / name).exists():
            print(f"keep     {name}")
        else:
            write_private(OUT / name, content())
            print(f"created  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
