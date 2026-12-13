"""Drafts: what the assistant wrote down for a member, waiting for their yes.

Opening a vote tells everyone, and booking a stay holds a place, so the chat does
neither in one go. The first tool saves a draft and the model shows it to the member;
the second tool does it, and only with a draft from an earlier message. So the member
has always seen what is done, and said something after seeing it, whatever the model
makes of a message.

A member has at most one draft of each kind. It goes once it is used, replaced, or a
day old, since a draft holds the member's own words.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.base.models import ChatDraft, User

KEPT = timedelta(days=1)


def save(db: Session, member: User, kind: str, details: dict[str, Any], now: datetime) -> None:
    """The member's draft of `kind`, replacing an earlier one. `now` is when the
    member's message came in."""
    db.execute(
        delete(ChatDraft).where(
            (ChatDraft.created_at < now - KEPT)
            | ((ChatDraft.user_id == member.id) & (ChatDraft.kind == kind))
        )
    )
    db.add(ChatDraft(user_id=member.id, kind=kind, details=details, created_at=now))
    db.flush()


def waiting(db: Session, member: User, kind: str, now: datetime) -> ChatDraft | None:
    """The member's draft of `kind` that is less than a day old, or None."""
    return db.scalar(
        select(ChatDraft).where(
            ChatDraft.user_id == member.id,
            ChatDraft.kind == kind,
            ChatDraft.created_at >= now - KEPT,
        )
    )


def from_earlier_message(draft: ChatDraft, now: datetime) -> bool:
    """Whether the draft was written before the message that came in at `now`: the
    member has seen it, and written since."""
    return draft.created_at < now


def used(db: Session, draft: ChatDraft) -> None:
    db.delete(draft)
    db.flush()
