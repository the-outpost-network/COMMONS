"""The chats with COMMONS, kept so that the next message continues them.

Each message the model read or wrote is kept as it was, in LangChain's own format:
the member's messages, COMMONS's answers, and the tool calls in between with what the
tools answered. The next message gets the chat so far as the model's own earlier turns,
so it sees what it did and how ("Booked: #4" came from `book_stay`), not only what it
said. Matrix holds only the text that was shown, so the chat can't be read back from
the room.

A member's private chat with COMMONS is one thread, whichever room it is in; a shared
room is one thread. What COMMONS sends by itself to a member or a room goes into the
same thread, so a reply to it continues it. LangChain trims what the model reads to
the latest messages, starting at a message from a person. Nothing is kept longer than
the chat setting's `kept_days`, and a member's own chat goes when they are deleted.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from langchain_core.messages import BaseMessage, messages_from_dict, messages_to_dict
from langchain_core.messages.utils import count_tokens_approximately, trim_messages
from pydantic import BaseModel, Field
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.base.models import ChatMessage, ConfigKV, User

SETTINGS_KEY = "chat"
# How much of the chat so far the model reads, beside the tools and the new message.
EARLIER_TOKENS = 3000
# More than ever fits in EARLIER_TOKENS, so trimming has the whole of it to choose from.
EARLIER_ROWS = 80


class ChatSettings(BaseModel):
    # How long a chat is kept: long enough to continue it, no longer.
    kept_days: int = Field(default=30, ge=1, le=365)


def settings(db: Session) -> ChatSettings:
    row = db.get(ConfigKV, SETTINGS_KEY)
    return ChatSettings() if row is None else ChatSettings.model_validate(row.value_json)


def private_thread(member: User) -> str:
    return f"member:{member.id}"


def room_thread(room_id: str) -> str:
    return f"room:{room_id}"


def earlier(db: Session, thread: str, now: datetime) -> list[BaseMessage]:
    """The chat so far, oldest first, as much as the model reads."""
    since = now - timedelta(days=settings(db).kept_days)
    rows = list(
        db.scalars(
            select(ChatMessage.message)
            .where(ChatMessage.thread == thread, ChatMessage.created_at >= since)
            .order_by(ChatMessage.id.desc())
            .limit(EARLIER_ROWS)
        )
    )
    return trim_messages(
        messages_from_dict(rows[::-1]),
        max_tokens=EARLIER_TOKENS,
        token_counter=count_tokens_approximately,
        strategy="last",
        start_on="human",
    )


def remember(
    db: Session, thread: str, author: User | None, messages: list[BaseMessage], now: datetime
) -> None:
    """Keep the messages of one turn: what came in, and everything the model did.
    Chats older than the setting go at the same time. The caller commits."""
    db.execute(
        delete(ChatMessage).where(
            ChatMessage.created_at < now - timedelta(days=settings(db).kept_days)
        )
    )
    for stored in _storable(messages_to_dict(messages)):
        is_from_person = stored["type"] == "human"
        db.add(
            ChatMessage(
                thread=thread,
                author_id=author.id if author is not None and is_from_person else None,
                message=stored,
                created_at=now,
            )
        )
    db.flush()


def wrote_by_itself_since(db: Session, thread: str, moment: datetime) -> bool:
    """Whether COMMONS has sent something here that nobody asked for since `moment`.
    Such a turn starts with a message no member wrote."""
    return (
        db.scalar(
            select(ChatMessage.id)
            .where(
                ChatMessage.thread == thread,
                ChatMessage.created_at > moment,
                ChatMessage.author_id.is_(None),
                ChatMessage.message["type"].astext == "human",
            )
            .limit(1)
        )
        is not None
    )


def _storable(value: Any) -> Any:
    """`value` without NUL characters, which PostgreSQL can't keep in JSON text."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_storable(v) for v in value]
    if isinstance(value, dict):
        return {k: _storable(v) for k, v in value.items()}
    return value


def forget(db: Session, member: User) -> None:
    """The member's private chat and what they wrote anywhere else. The caller commits."""
    db.execute(
        delete(ChatMessage).where(
            or_(ChatMessage.thread == private_thread(member), ChatMessage.author_id == member.id)
        )
    )


def export(db: Session, member: User) -> list[dict[str, Any]]:
    """The member's private chat and their own messages in rooms, for their data export."""
    rows = db.scalars(
        select(ChatMessage)
        .where(
            or_(ChatMessage.thread == private_thread(member), ChatMessage.author_id == member.id)
        )
        .order_by(ChatMessage.id)
    )
    return [{"at": row.created_at.isoformat(), **row.message} for row in rows]
