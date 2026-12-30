"""Drafts: what the assistant wrote down for a member, waiting for their yes.

Opening a vote tells everyone, and booking a stay holds a place, so the chat does
neither in one go. The first tool saves a draft and the model shows it to the member;
the second tool does it, and only with a draft from an earlier message. So the member
has always seen what is done, and said something after seeing it, whatever the model
makes of a message.

COMMONS also writes by itself: a vote opens, a stay begins. A "yes" after that may be
the answer to the newer message. So when COMMONS has written since the draft, the second
tool does it only if the member's message, or the one it replies to, names what the
draft is about. Otherwise nothing happens yet, and COMMONS asks whether that is meant.

A member has at most one draft of each kind. It goes once it is used, replaced, or a
day old, since a draft holds the member's own words.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.base import chat_memory
from app.base.chat_parts import Turn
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


def may_mean_something_else(db: Session, turn: Turn, draft: ChatDraft, about: str) -> bool:
    """Whether the member's yes may be to something COMMONS wrote after the draft.

    `about`: what the draft is about, in words. If so the draft counts as shown again
    now, because COMMONS asks about it in its answer, so a yes to that is to the draft.
    """
    if not chat_memory.wrote_by_itself_since(db, turn.thread, draft.created_at):
        return False
    if _words(turn.said) & _words(about):
        return False
    draft.created_at = turn.now
    db.flush()
    return True


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w{4,}", text.casefold()))


def used(db: Session, draft: ChatDraft) -> None:
    db.delete(draft)
    db.flush()
