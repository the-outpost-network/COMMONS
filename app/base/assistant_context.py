"""What the model reads: the chat, as one human message.

It opens with when it is and what kind of chat this is, then the chat so far as a
transcript (who wrote what), then the member's new message. Earlier replies of COMMONS
are part of that transcript, not the model's own turns: the bot reads only their text
back from the room, without the tool calls that produced them, and a model that sees
itself answer "Logged: 3 m³" without a tool call does the same the next time.

When it is stays out of the system prompt so that the system prompt, which comes before
the tool list in SmolLM3's template, is the same for every message: llama-server then
keeps the tool list in its cache instead of reading it again, which takes half a minute
on a CPU, each time the minute changes.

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
    """When it is and who can read the chat."""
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

    def earlier_lines(self) -> str:
        """The chat so far as a transcript, as much as fits."""
        return "\n".join(f"{self._who(turn)}: {turn['content']}" for turn in self._recent())

    def messages(self, situation: str) -> list[BaseMessage]:
        lines = [f"{self._who(turn)}: {turn['content']}" for turn in self._recent()]
        if not lines:
            chat = en.ASSISTANT_FIRST.format(message=self.message)
        else:
            chat = en.ASSISTANT_EARLIER.format(earlier="\n".join(lines), message=self.message)
        return [HumanMessage(f"{situation}\n\n{chat}")]

    @staticmethod
    def _who(turn: dict[str, str]) -> str:
        if turn["role"] == "assistant":
            return "COMMONS"
        if turn["role"] == "user":
            return en.ASSISTANT_MEMBER
        return turn.get("name") or en.ASSISTANT_SOMEONE
