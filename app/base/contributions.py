"""What a feature tells a member about their own contributions.

A feature adds these parts (see app/base/features.py):

- `contributions`: `(db, member, now) -> Section`, a section of the member's
  contribution page and a line of the chat answer to "what did I contribute?".
- `badge_counters`: participation counters by name, each
  `(db, member, tz, now) -> list[datetime]`, the moments its value went up.
- `member_export`: `(db, member) -> dict`, the member's own rows for their data export.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Section:
    template: str
    data: Any
    chat: str
