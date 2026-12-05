"""What an action in a chat led to, for every module that acts on a member's message."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class Outcome:
    """`done`: something was written, and `reply` says what, in code's own words.

    `pending`: nothing is written yet; `reply` asks, and the member's yes does it.
    Neither: nothing happened, and `reply` says why or what is missing.
    `misread`: it was about something nobody in the chat mentioned.
    """

    reply: str
    pending: Any = None
    done: bool = False
    misread: bool = False
