"""Answering a message of COMMONS with one tap: an emoji under it.

A message that can be answered so goes out with `keys` (app/notifications/outbox.py): the
bot adds them as reactions to tap and says which chat message shows it. Each feature says
what a tap on its kinds means under the part "taps" (kind -> `Handler`).

A tap counts only on the member's own message, in the private chat it was sent to.
The chat server keeps reactions unencrypted, so nothing secret is ever asked this way.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import community_room, decision_log, features
from app.base.models import User
from app.notifications.models import Notification


class Handler(Protocol):
    def __call__(
        self,
        db: Session,
        member: User,
        message: Notification,
        key: str,
        *,
        signer: decision_log.Signer,
        now: datetime,
        tz: ZoneInfo,
    ) -> str | None:
        """Do what the tap says, commit, and return the answer; None: it says nothing."""


def handlers(db: Session) -> dict[str, Handler]:
    out: dict[str, Handler] = {}
    for more in features.parts(db, "taps"):
        out.update(more)
    return out


def shown(db: Session, notification_id: int, room_id: str, event_id: str) -> bool:
    """Remember which chat message shows a private message. The caller commits."""
    n = db.get(Notification, notification_id)
    if n is None or n.user_id is None:
        return False
    n.chat_message_id = event_id
    n.details = {**n.details, "room_id": room_id}
    return True


def tapped_message(db: Session, event_id: str) -> Notification | None:
    """The private message shown as `event_id`, if a tap on it can mean something."""
    n = db.scalar(
        select(Notification).where(
            Notification.chat_message_id == event_id, Notification.user_id.is_not(None)
        )
    )
    return n if n is not None and n.kind in handlers(db) else None


def tap(
    db: Session,
    member: User,
    message: Notification,
    key: str,
    *,
    room_id: str,
    signer: decision_log.Signer,
    now: datetime,
    tz: ZoneInfo,
) -> str | None:
    """What to answer to a tap; None when it is not an answer to anything."""
    if message.user_id != member.id or message.details.get("room_id") != room_id:
        return None
    if community_room.is_shared_room(db, room_id):
        return None
    return handlers(db)[message.kind](db, member, message, key, signer=signer, now=now, tz=tz)
