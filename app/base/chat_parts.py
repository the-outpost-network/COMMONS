"""What a feature adds to the chat assistant: its `chat` part (app/base/features.py).

The Base's assistant (app/base/assistant.py) gives the model tools to look things up,
read the community's guide, see the weather and the member's own profile, and change
the member's own name. Everything else a member can do in the chat comes from the
features that are on, each through one `ChatPart`: its tools, what the model sees
with a message that names something of theirs, and what `look_up` knows about the
names it owns. Every method has a default that adds nothing.

A tool acts as the member who is writing, through the same services as the web pages,
so it has the same rights checks. What it returns is code's own words.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from langchain_core.messages import BaseMessage
from langchain_core.tools import BaseTool
from sqlalchemy.orm import Session

from app.base import decision_log
from app.base.models import User


@dataclass(frozen=True)
class Turn:
    """One message, and what the tools need to act on it."""

    # None: a message COMMONS writes to the community room by itself.
    member: User | None
    room_id: str
    # A 1:1 chat with the bot: the only place a ballot is cast, because in a shared
    # room the message itself would show the choice.
    direct: bool
    now: datetime  # UTC
    tz: ZoneInfo
    signer: decision_log.Signer | None
    thread: str = ""  # the chat it belongs to (app/base/chat_memory.py)
    # What the member wrote, with the message they replied to, if any.
    said: str = ""


class ChatPart:
    # Where this part's tools go among the others' in what the model reads.
    position = 50

    def tools(self, db: Session, turn: Turn) -> list[BaseTool]:
        """The tools the model may use for this message."""
        return []

    def sees(self, db: Session, turn: Turn, message: str) -> list[str]:
        """What the model should know with this message: facts about what it, or
        COMMONS' message it answers, names. Only what fits, so the prompt stays short."""
        return []

    def look_up(self, db: Session, turn: Turn, words: str) -> list[str]:
        """What COMMONS knows about whatever `words` names, as plain facts."""
        return []

    def without_secrets(self, history: list[dict[str, str]]) -> list[dict[str, str]]:
        """The chat as the model may read it."""
        return history

    def keeps_out(self, turn: list[BaseMessage]) -> bool:
        """Whether this turn of the chat must not be kept for later turns."""
        return False

    def hides(self, quoted: str) -> bool:
        """Whether the message replied to must stay out of the model's chat."""
        return False
