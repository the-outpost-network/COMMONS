"""What the model reads for a new message, beside the chat so far (chat_memory.py).

One human message: when it is and what kind of chat this is, then the message. In a
room others can read, it also says who writes, and what was said in the room since
COMMONS last answered there, with who said it, as the bot read it from the room: that
isn't kept, and it tells the model what people are talking about.

When it is stays out of the system prompt so that the system prompt, which comes before
the tool list in the chat template, is the same for every message: llama-server then
keeps the tool list in its cache instead of reading it again each time the minute
changes.

Text from members only ever goes into human messages, never into the system prompt.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from langchain_core.messages import HumanMessage

from app.i18n import en

MEANWHILE_CHARS = 3000
QUOTE_CHARS = 1500


def situation(now: datetime, tz: ZoneInfo, *, direct: bool) -> str:
    """When it is and who can read the chat."""
    local = now.astimezone(tz)
    where = en.ASSISTANT_DIRECT_CHAT if direct else en.ASSISTANT_SHARED_ROOM
    return en.ASSISTANT_NOW.format(now=f"{local:%A} {local.day} {local:%B %Y, %H:%M}", where=where)


@dataclass(frozen=True)
class Chat:
    """The member's new message, and in a shared room who wrote it and what the room
    said before it."""

    text: str
    quoted: str = ""
    writer: str = ""  # who writes, in a room others can read
    # The room's latest messages as the bot read them, oldest first: role user (the
    # writer), assistant (COMMONS) or other (with "name"), and content.
    room: list[dict[str, str]] = field(default_factory=list)

    @property
    def message(self) -> str:
        if not self.quoted:
            return self.text
        return en.ASSISTANT_REPLYING_TO.format(quoted=self.quoted[:QUOTE_CHARS], text=self.text)

    def meanwhile(self) -> list[str]:
        """What was said in the room since COMMONS last answered there, as fits."""
        answered = [i for i, t in enumerate(self.room) if t["role"] == "assistant"]
        since = self.room[answered[-1] + 1 :] if answered else self.room
        lines, room = [], MEANWHILE_CHARS
        for turn in reversed(since):
            line = f"{self._who(turn)}: {turn['content']}"
            room -= len(line)
            if room < 0:
                break
            lines.append(line)
        return lines[::-1]

    def human(self, situation: str) -> HumanMessage:
        if not self.writer:
            return HumanMessage(f"{situation}\n\n{self.message}")
        said = en.ASSISTANT_WRITES.format(name=self.writer, message=self.message)
        lines = self.meanwhile()
        if lines:
            said = en.ASSISTANT_MEANWHILE.format(lines="\n".join(lines), said=said)
        return HumanMessage(f"{situation}\n\n{said}")

    def _who(self, turn: dict[str, str]) -> str:
        if turn["role"] == "user":
            return self.writer
        return turn.get("name") or en.ASSISTANT_SOMEONE
