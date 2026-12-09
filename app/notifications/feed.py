"""The COMMONS room: one short line per change, as notifications without a user (D6).

Services only publish events (app/base/events.py). Just before a session commits,
this module writes the line of each event a feature has one for and queues it as a
notification for the room, in the same transaction as the change: the line exists
exactly when the change does, and says what was true then. After the commit the
open event streams are woken, and /internal/events hands each due line to the bot.

Each feature says which of its events reach the room under the part "room_lines"
(event kind -> `RoomLine`). A feature may add lines that follow from a write under
"feed_follow_ups", as Resources does for low levels. Lines of a feature that is off
are not written.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import event as sa_event
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import features
from app.base.events import PENDING, Event
from app.base.models import DecisionLog, User, utcnow
from app.i18n import en
from app.notifications import outbox
from app.notifications.models import Notification

SUMMARY_MAX = 500
NAME = "notifications"

Build = Callable[[Session, Event], dict[str, Any] | None]
OnSend = Callable[[Session, Notification], dict[str, Any]]


@dataclass(frozen=True)
class RoomLine:
    """How one kind of event reaches the room.

    `subject`: what it is about, and the event's key for its id. `build` writes the
    line from the event's data at the change: {"summary": ..., plus what the bot
    needs}; None if there is nothing to say. `on_send` adds what is only known when
    the line goes out (the chat message a vote result replies to).
    """

    subject: tuple[str, str] | None
    build: Build
    on_send: OnSend | None = None


def who(member: User | None) -> str:
    return outbox.display_name(member)


def _anchor_line(db: Session, e: Event) -> dict[str, Any]:
    """The decision log's head, for members to keep (app/base/anchors.py)."""
    return {"summary": en.FEED_ANCHOR.format(seq=e.data["seq"], hash=e.data["hash"])}


OWN_LINES: dict[str, RoomLine] = {
    "log.anchored": RoomLine(None, _anchor_line),
}


def lines(db: Session) -> dict[str, RoomLine]:
    out = dict(OWN_LINES)
    for more in features.parts(db, "room_lines"):
        out.update(more)
    return out


def item(db: Session, n: Notification, line: RoomLine | None) -> dict[str, Any]:
    """A room notification as the bot gets it."""
    made = dict(n.details)
    if line is not None and line.on_send is not None:
        made.update(line.on_send(db, n))
    summary = str(made.pop("summary", ""))[:SUMMARY_MAX]
    return {"id": n.id, "kind": n.kind, "at": n.created_at.isoformat(), "summary": summary, **made}


def _due(db: Session, after: int | None, now: datetime, limit: int):
    q = select(Notification).where(Notification.user_id.is_(None), Notification.send_at <= now)
    if after is not None:
        q = q.where(Notification.id > after)
    return db.scalars(q.order_by(Notification.id).limit(limit))


def since(db: Session, last_id: int | None, limit: int = 100) -> list[dict[str, Any]]:
    """Due room lines after `last_id`, oldest first, written now and marked as sent."""
    now = utcnow()
    known = lines(db)
    out = []
    for n in _due(db, last_id, now, limit):
        out.append(item(db, n, known.get(n.kind)))
        if n.sent_at is None:
            n.sent_at = now
    db.commit()
    return out


def latest_id(db: Session) -> int:
    """The newest room line that is due: where a bot without history begins."""
    return (
        db.scalar(
            select(Notification.id)
            .where(Notification.user_id.is_(None), Notification.send_at <= utcnow())
            .order_by(Notification.id.desc())
            .limit(1)
        )
        or 0
    )


def scope(db: Session) -> str:
    """Which database's lines these are: their ids mean nothing in another one.

    The start of the decision log's first hash: it differs between databases and
    between two seedings of the demo, and a restored backup keeps it.
    """
    first = db.scalar(select(DecisionLog.entry_hash).order_by(DecisionLog.seq).limit(1))
    return (first or "")[:16]


def latest(db: Session, kind: str, subject: tuple[str, int]) -> Notification | None:
    """The newest room notification of `kind` about `subject` (a vote's announcement)."""
    return db.scalar(
        select(Notification)
        .where(
            Notification.user_id.is_(None),
            Notification.kind == kind,
            Notification.subject_kind == subject[0],
            Notification.subject_id == subject[1],
        )
        .order_by(Notification.id.desc())
        .limit(1)
    )


# --- writing the rows ---------------------------------------------------------------


def _queue(session: Session, line: RoomLine, e: Event) -> None:
    made = line.build(session, e)
    if not made:
        return
    subject = (line.subject[0], e.data[line.subject[1]]) if line.subject else None
    outbox.queue(session, e.kind, subject=subject, details=made)


@sa_event.listens_for(Session, "before_commit")
def _write_feed(session: Session) -> None:
    pending: list[Event] = session.info.get(PENDING) or []
    if not pending or not features.is_on(session, NAME):
        return
    known = lines(session)
    for e in pending:
        line = known.get(e.kind)
        if line is not None:
            _queue(session, line, e)
    for follow_ups in features.parts(session, "feed_follow_ups"):
        for kind, subject, made in follow_ups(session, pending):
            outbox.queue(session, kind, subject=subject, details=made)


def topic(db: Session) -> str | None:
    """The room topic, from the first feature that has one (Resources: the levels)."""
    for make in features.parts(db, "room_topic"):
        return make(db)
    return None
