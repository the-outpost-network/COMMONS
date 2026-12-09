"""The COMMONS room: a short post per change, as notifications without a user (D6).

Services only publish events (app/base/events.py). Just before a session commits,
this module takes down the facts of each event a feature has a room line for and
queues them as a notification for the room, in the same transaction as the change:
it exists exactly when the change does, and says what was true then. After the
commit the open event streams are woken; /internal/events has COMMONS' agent write
each due post in its own words, after the room's earlier posts, and hands it to the
bot. The text is kept, so a post sent again says the same.

Each feature says which of its events reach the room under the part "room_lines"
(event kind -> `RoomLine`). A feature may add lines that follow from a write under
"feed_follow_ups", as Resources does for low levels. Lines of a feature that is off
are not written.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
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

TEXT_MAX = 1500
HISTORY = 10  # earlier posts the agent reads before writing the next
NAME = "notifications"

Build = Callable[[Session, Event], dict[str, Any] | None]
OnSend = Callable[[Session, Notification], dict[str, Any]]


@dataclass(frozen=True)
class RoomLine:
    """How one kind of event reaches the room.

    `subject`: what it is about, and the event's key for its id. `build` takes down
    the facts at the change: {"facts": ..., plus what the bot needs}; None if there
    is nothing to say. `on_send` adds what is only known when the post goes out (the
    chat message a vote result replies to).
    """

    subject: tuple[str, str] | None
    build: Build
    on_send: OnSend | None = None


def who(member: User | None) -> str:
    return outbox.display_name(member)


def _anchor_line(db: Session, e: Event) -> dict[str, Any]:
    """The decision log's head, for members to keep (app/base/anchors.py)."""
    return {"facts": en.FEED_ANCHOR.format(seq=e.data["seq"], hash=e.data["hash"])}


OWN_LINES: dict[str, RoomLine] = {
    "log.anchored": RoomLine(None, _anchor_line),
}


def lines(db: Session) -> dict[str, RoomLine]:
    out = dict(OWN_LINES)
    for more in features.parts(db, "room_lines"):
        out.update(more)
    return out


def item(db: Session, n: Notification, line: RoomLine | None) -> dict[str, Any]:
    """A written room post as the bot gets it."""
    made = {k: v for k, v in n.details.items() if k != "facts"}
    if line is not None and line.on_send is not None:
        made.update(line.on_send(db, n))
    text = str(made.pop("text", ""))[:TEXT_MAX]
    out = {"id": n.id, "kind": n.kind, "at": n.created_at.isoformat(), **made}
    out.update(summary=text, text=text)
    if "entry_id" in made:
        out["line"] = text  # the post about that entry, which a quick fix replaces
    return out


def due_ids(db: Session, after: int | None, limit: int = 100) -> list[int]:
    """Room posts that are due after `after`, oldest first."""
    q = select(Notification.id).where(
        Notification.user_id.is_(None), Notification.send_at <= utcnow()
    )
    if after is not None:
        q = q.where(Notification.id > after)
    return list(db.scalars(q.order_by(Notification.id).limit(limit)))


def _earlier_posts(db: Session, before: int) -> list[dict[str, str]]:
    texts = db.scalars(
        select(Notification.details["text"].astext)
        .where(
            Notification.user_id.is_(None),
            Notification.id < before,
            Notification.details.has_key("text"),
        )
        .order_by(Notification.id.desc())
        .limit(HISTORY)
    )
    return [{"role": "assistant", "content": t} for t in reversed(list(texts))]


async def written(db: Session, writer: outbox.Writer, notification_id: int) -> dict | None:
    """The room post, written by the agent the first time and marked as sent.
    None while the model can't write it; it is asked again later."""
    n = db.get(Notification, notification_id)
    if not n.details.get("text"):
        facts, history = n.details.get("facts", ""), _earlier_posts(db, n.id)
        db.commit()  # no open transaction while the model is thinking
        text = await writer.write_message(db, facts, member=None, history=history)
        if text is None:
            return None
        n = db.get(Notification, notification_id)
        n.details = {**n.details, "text": text}
    if n.sent_at is None:
        n.sent_at = utcnow()
    made = item(db, n, lines(db).get(n.kind))
    db.commit()
    return made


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
