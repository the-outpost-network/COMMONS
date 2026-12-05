"""What the model gets to read: the chat, and what COMMONS knows right now.

A small model is good at using what is in front of it and bad at knowing what to look
up. So code puts the current state in front of it: the weather, who the member is,
and what the features that are on know (levels, things and who has them, the
member's bookings, open votes). Every fact comes from the database.

All of this holds text that members wrote (questions of votes, names, messages), so it
goes into user turns only, never into the system prompt.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base import members
from app.base.chat_parts import ChatPart, StateLines
from app.base.models import Member
from app.i18n import en

CHAT_CHARS = 5000
STATE_CHARS = 4500
QUOTE_CHARS = 1500


def short_name(member: Member) -> str:
    """The name used for the member in the chat: one plain word the grammar can hold."""
    words = (member.display_name or "").split()
    return words[0] if words and words[0].isascii() and words[0].isalnum() else en.ASSISTANT_MEMBER


@dataclass(frozen=True)
class Chat:
    """The chat so far and the member's last message, as the model reads them."""

    member_name: str
    earlier: list[dict[str, str]]  # role user / assistant / other, content, name (other)
    text: str
    quoted: str = ""

    @property
    def message(self) -> str:
        if not self.quoted:
            return self.text
        return en.ASSISTANT_REPLYING_TO.format(quoted=self.quoted[:QUOTE_CHARS], text=self.text)

    def _speaker(self, turn: dict[str, str]) -> str:
        if turn["role"] == "assistant":
            return "COMMONS"
        return self.member_name if turn["role"] == "user" else turn.get("name", "")

    def _recent(self) -> list[dict[str, str]]:
        kept: list[dict[str, str]] = []
        room = CHAT_CHARS - len(self.message)
        for turn in reversed(self.earlier):
            room -= len(turn["content"])
            if room < 0:
                break
            kept.append(turn)
        return kept[::-1]

    def transcript(self) -> str:
        lines = [f"{self._speaker(t)}: {t['content']}" for t in self._recent()]
        return "\n\n".join([*lines, f"{self.member_name}: {self.message}"])

    def turns(self) -> list[dict[str, str]]:
        """The same chat as model turns; other people's messages carry their name."""
        out = []
        for t in self._recent():
            content = t["content"]
            if t["role"] == "other":
                content = f"{self._speaker(t)}: {content}"
            role = "assistant" if t["role"] == "assistant" else "user"
            out.append({"role": role, "content": content})
        return out


def names_in_use(
    db: Session, now: datetime, parts: Sequence[ChatPart], without: frozenset[str] = frozenset()
) -> str:
    """The words the community uses, so "the tank" is Water and "the van vote" is #13.

    Not those of tools in `without`: a small model copies what it reads.
    """
    return "\n".join(line for part in parts for line in part.names_in_use(db, now, without))


def state(
    db: Session,
    member: Member,
    *,
    now: datetime,
    tz: ZoneInfo,
    weather: str,
    contributions: str,
    direct: bool,
    parts: Sequence[ChatPart],
) -> str:
    """What COMMONS knows right now, as plain text. How anyone voted is never in it."""
    about = [f"{members.member_name(member)} ({', '.join(sorted(member.role_names))})"]
    sections = []
    for part in parts:
        about += part.about_member(db, member, now, direct)
        sections += part.state(db, member, now, tz)
    sections += [
        StateLines(50, en.STATE_WEATHER, weather),
        StateLines(60, en.STATE_MEMBER, "; ".join(about)),
        StateLines(80, en.STATE_CONTRIBUTIONS, contributions),
    ]
    sections.sort(key=lambda s: s.position)
    return "\n\n".join(f"{s.head}\n{s.body}" for s in sections if s.body)[:STATE_CHARS]
