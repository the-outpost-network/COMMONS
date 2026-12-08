"""What the model reads: the chat, as one human message.

The chat so far comes first, as a transcript (who wrote what), then the member's new
message. Earlier replies of COMMONS are part of that transcript, not the model's own
turns: the bot reads only their text back from the room, without the tool calls that
produced them, and a model that sees itself answer "Logged: 3 m³" without a tool call
does the same the next time. When it is and what kind of chat this is goes into the
system prompt (`situation`): no member wrote it.

Text from members only ever goes into human messages, never into the system prompt.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from langchain_core.messages import BaseMessage, HumanMessage

from app.i18n import en

CHAT_CHARS = 5000
QUOTE_CHARS = 1500


def situation(now: datetime, tz: ZoneInfo, *, direct: bool) -> str:
    """When it is and who can read the chat, for the system prompt."""
    local = now.astimezone(tz)
    where = en.ASSISTANT_DIRECT_CHAT if direct else en.ASSISTANT_SHARED_ROOM
    return en.ASSISTANT_NOW.format(now=f"{local:%A} {local.day} {local:%B %Y, %H:%M}", where=where)


@dataclass(frozen=True)
class Chat:
    """The chat so far and the member's last message."""

    earlier: list[dict[str, str]]  # role user / assistant / other, content, name (other)
    text: str
    quoted: str = ""

    @property
    def message(self) -> str:
        if not self.quoted:
            return self.text
        return en.ASSISTANT_REPLYING_TO.format(quoted=self.quoted[:QUOTE_CHARS], text=self.text)

    def _recent(self) -> list[dict[str, str]]:
        kept: list[dict[str, str]] = []
        room = CHAT_CHARS - len(self.message)
        for turn in reversed(self.earlier):
            room -= len(turn["content"])
            if room < 0:
                break
            kept.append(turn)
        return kept[::-1]

    def messages(self) -> list[BaseMessage]:
        lines = [f"{self._who(turn)}: {turn['content']}" for turn in self._recent()]
        if not lines:
            return [HumanMessage(self.message)]
        earlier = "\n".join(lines)
        return [HumanMessage(en.ASSISTANT_EARLIER.format(earlier=earlier, message=self.message))]

    @staticmethod
    def _who(turn: dict[str, str]) -> str:
        if turn["role"] == "assistant":
            return "COMMONS"
        if turn["role"] == "user":
            return en.ASSISTANT_MEMBER
        return turn.get("name") or en.ASSISTANT_SOMEONE
