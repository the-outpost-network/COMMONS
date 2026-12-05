"""What a feature adds to the chat assistant: its `chat` part (app/base/features.py).

The Base's assistant (app/base/assistant.py) understands a message, talks, takes up
offers and changes the member's own name. What a member can do beyond that comes
from the features that are on, each through one `ChatPart`. Every method has a
default that adds nothing, so a feature overrides only what it has.

A part acts as the member and through the same services as the web pages, and
returns code's own words (`Outcome`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base import decision_log
from app.base.assistant_tools import Tool
from app.base.chat_outcome import Outcome
from app.base.models import Member

if TYPE_CHECKING:
    from app.base.assistant_context import Chat


@dataclass(frozen=True)
class Turn:
    """One message, and what the assistant knows while it handles it."""

    member: Member
    chat: Chat
    room_id: str
    # A 1:1 chat with the bot, the only place a ballot is accepted.
    direct: bool
    # The bot's message this one replies to, if any.
    reply_to: str | None
    now: datetime  # UTC
    tz: ZoneInfo
    signer: decision_log.Signer | None
    # The message, after the member's earlier answers to what COMMONS asked them.
    said: str


@dataclass(frozen=True)
class StateLines:
    """A section of the current state.

    `position`: where it goes among the others. What rarely changes and is the same
    for everyone comes first (below 50, where the weather is), because the model
    server keeps what it has read up to the first difference, and reading is slow on
    a CPU. Then the member (60), the member's own things (70) and their
    contributions (80).
    """

    position: int
    head: str
    body: str


class ChatPart:
    # Where this part's tools go among the others' in what the model reads, and when
    # its fixed phrasings are tried.
    position = 50

    def tools(self, db: Session, now: datetime) -> list[Tool]:
        """The tools the model may pick right now, naming only what exists."""
        return []

    def carry_out(
        self, db: Session, turn: Turn, step: dict[str, Any], offer: Any
    ) -> Outcome | None:
        """Do what the model picked from this part's tools; None when it only needs an answer."""
        return None

    def misread_tools(self, tool: str) -> frozenset[str]:
        """Tools to leave out of the second look when `tool` was about something nobody said."""
        return frozenset({tool})

    def names_in_use(self, db: Session, now: datetime, without: frozenset[str]) -> list[str]:
        """The words the community uses, so "the tank" is Water. Not those of tools in
        `without`: a small model copies what it reads."""
        return []

    def state(self, db: Session, member: Member, now: datetime, tz: ZoneInfo) -> list[StateLines]:
        """What COMMONS knows right now, as plain text. How anyone voted is never in it."""
        return []

    def about_member(self, db: Session, member: Member, now: datetime, direct: bool) -> list[str]:
        """More about the member, for the member's line of the state."""
        return []

    def without_secrets(self, history: list[dict[str, str]]) -> list[dict[str, str]]:
        """The chat as the model may read it."""
        return history

    def hides(self, quoted: str) -> bool:
        """Whether the message replied to must stay out of the model's chat."""
        return False

    async def before_model(self, db: Session, turn: Turn) -> str | None:
        """Messages that leave nothing to understand, answered without the model."""
        return None

    def without_model(self, db: Session, turn: Turn) -> Outcome | None:
        """Fixed phrasings, for when the model server is down."""
        return None

    def accept(self, db: Session, turn: Turn, offer: Any, *, by_model: bool) -> Outcome | None:
        """The member said yes to this part's offer: do it, with every check again.

        None when the offer isn't this part's, or (`by_model`: the model read a yes)
        when it needs a clearer yes than that.
        """
        return None

    def declined(self, offer: Any) -> str | None:
        """What to say when the member says no to this part's offer."""
        return None

    def offer_note(self, offer: Any) -> str | None:
        """What the model reads in place of this part's offer, if it must not read it."""
        return None
