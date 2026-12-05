"""The chat outbox: private messages the bot still has to send.

A message waits in `chat_notification`, written in the same transaction as the
change it is about, so a restart of the bot loses none. The bot fetches what is
ready over the internal API and confirms delivery. Features add their own kinds
of messages under the part "outbox": given the waiting rows, they return the ones
of theirs that may go out now.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import community_room, features
from app.base.models import Member, utcnow
from app.i18n import en
from app.notifications.models import ChatNotification

MAX_PENDING = 20
MAX_AGE = timedelta(days=3)  # older undelivered messages are no longer news
NAME = "notifications"


class Bold(str):
    """A line shown in bold where the chat app supports it."""


Block = list[str]


def render(blocks: list[Block]) -> tuple[str, str]:
    """Plain text and escaped HTML of the same message; all values are escaped here."""
    used = [[line for line in block if line] for block in blocks]
    used = [block for block in used if block]
    text = "\n\n".join("\n".join(block) for block in used)
    parts = []
    for block in used:
        lines = [
            f"<strong>{escape(line)}</strong>" if isinstance(line, Bold) else escape(line)
            for line in block
        ]
        parts.append("<p>" + "<br>".join(lines) + "</p>")
    return text, "".join(parts)


WELCOME_WAIT_TRIES = 3 * 24 * 60 * 4  # the bot keeps waiting for the invite to be accepted


def welcome_item(db: Session, n: ChatNotification) -> dict[str, Any] | None:
    """A new member's first private message, and an invite to the COMMONS room."""
    member = db.get(Member, n.member_id)
    if member is None or not member.is_active:
        return None
    name = member.display_name or member.matrix_user_id.removeprefix("@").split(":", 1)[0]
    text, html = render(
        [
            [Bold(en.WELCOME_HEAD.format(name=name)), en.WELCOME_INTRO],
            [Bold(en.WELCOME_WHAT), *en.WELCOME_LINES],
            [en.WELCOME_VOTES],
            [en.WELCOME_HELP],
        ]
    )
    return {
        "id": n.id,
        "text": text,
        "html": html,
        "recipients": [member.matrix_user_id],
        "proposal_id": None,
        "keys": [],
        "invite_to": community_room.current(db),
        "max_tries": WELCOME_WAIT_TRIES,
    }


def queue_welcome(db: Session, member: Member) -> None:
    """Ask the bot to open a private chat with a new member and say hello (once)."""
    exists = db.scalar(
        select(ChatNotification.id).where(
            ChatNotification.kind == "welcome", ChatNotification.member_id == member.id
        )
    )
    if exists is None:
        db.add(ChatNotification(kind="welcome", member_id=member.id, created_at=utcnow()))
        db.flush()


def waiting(db: Session, now: datetime) -> list[ChatNotification]:
    """Undelivered messages that are still news, oldest first."""
    return list(
        db.scalars(
            select(ChatNotification)
            .where(
                ChatNotification.delivered_at.is_(None),
                ChatNotification.created_at >= now - MAX_AGE,
            )
            .order_by(ChatNotification.id)
        )
    )


def pending(db: Session, *, now: datetime, tz: ZoneInfo) -> list[dict[str, Any]]:
    """Messages ready for the bot, oldest first."""
    rows = waiting(db, now)
    ready: dict[int, dict[str, Any]] = {}
    for n in rows:
        if n.kind == "welcome":
            item = welcome_item(db, n)
            if item is not None:
                ready[n.id] = item
    others = [n for n in rows if n.kind != "welcome"]
    for messages in features.parts(db, "outbox"):
        ready.update(messages(db, others, now=now, tz=tz))
    return [ready[n.id] for n in rows if n.id in ready][:MAX_PENDING]


def mark_delivered(db: Session, notification_id: int, now: datetime) -> bool:
    n = db.get(ChatNotification, notification_id)
    if n is None:
        return False
    if n.delivered_at is None:
        n.delivered_at = now
    return True
