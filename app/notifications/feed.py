"""The event feed: one short line per change, for the COMMONS room (D6).

Services only publish events (app/base/events.py). Just before a session commits,
this module turns each event it has a formatter for into an `event_feed` row,
in the same transaction as the change: the line exists exactly when the change
does. The event that subscribers get after the commit carries the row as
`data["feed"]`, which /internal/events streams to the bot.

Every word is written by code from the database, never by the model. Each
feature says how its events read under the part "feed_lines" (event kind ->
line), and may add lines that follow from a write under "feed_follow_ups", as
Resources does for low levels. Lines of a feature that is off are not written.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import event as sa_event
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import features
from app.base.events import PENDING, Event
from app.base.models import DecisionLog, Member, utcnow
from app.i18n import en
from app.notifications.models import EventFeed

SUMMARY_MAX = 500
NAME = "notifications"


def who(member: Member | None) -> str:
    if member is None:
        return en.FEED_SOMEONE
    return member.display_name or member.matrix_user_id.removeprefix("@").split(":", 1)[0]


def _backup_failed_item(db: Session, e: Event) -> dict[str, Any] | None:
    """A failed nightly backup (app/notifications/backup_alert.py): a message to one admin."""
    m = db.get(Member, e.data["member_id"])
    if m is None:
        return None
    reason = en.BACKUP_FAILED_REASONS.get(e.data["reason"], en.BACKUP_FAILED_REASONS["other"])
    return {
        "member_id": None,
        "summary": en.BACKUP_FAILED.format(reason=reason),
        "to": m.matrix_user_id,
    }


def _anchor_item(db: Session, e: Event) -> dict[str, Any] | None:
    """The decision log's head, for members to keep (app/base/anchors.py)."""
    return {
        "member_id": None,
        "summary": en.FEED_ANCHOR.format(seq=e.data["seq"], hash=e.data["hash"]),
    }


OWN_LINES: dict[str, Callable[[Session, Event], dict[str, Any] | None]] = {
    "backup.failed": _backup_failed_item,
    "log.anchored": _anchor_item,
}


def item(row: EventFeed) -> dict[str, Any]:
    """A feed row as the bot gets it (also on replay after a reconnect)."""
    return {
        "id": row.id,
        "kind": row.kind,
        "at": row.created_at.isoformat(),
        "summary": row.summary,
        **row.data,
    }


def since(db: Session, last_id: int, limit: int = 100) -> list[dict[str, Any]]:
    """Feed items after `last_id`, oldest first (what a reconnecting bot missed)."""
    rows = db.scalars(
        select(EventFeed).where(EventFeed.id > last_id).order_by(EventFeed.id).limit(limit)
    )
    return [item(r) for r in rows]


def latest_id(db: Session) -> int:
    return db.scalar(select(EventFeed.id).order_by(EventFeed.id.desc()).limit(1)) or 0


def scope(db: Session) -> str:
    """Which database's feed this is: feed ids mean nothing in another one.

    The start of the decision log's first hash: it differs between databases and
    between two seedings of the demo, and a restored backup keeps it.
    """
    first = db.scalar(select(DecisionLog.entry_hash).order_by(DecisionLog.seq).limit(1))
    return (first or "")[:16]


# --- writing the rows ---------------------------------------------------------------


def _add_row(session: Session, kind: str, made: dict[str, Any]) -> dict[str, Any]:
    member_id = made.pop("member_id")
    summary = made.pop("summary")[:SUMMARY_MAX]
    row = EventFeed(kind=kind, member_id=member_id, summary=summary, data=made, created_at=utcnow())
    session.add(row)
    session.flush()
    return item(row)


@sa_event.listens_for(Session, "before_commit")
def _write_feed(session: Session) -> None:
    pending: list[Event] = session.info.get(PENDING) or []
    if not pending or not features.is_on(session, NAME):
        return
    lines = dict(OWN_LINES)
    for more in features.parts(session, "feed_lines"):
        lines.update(more)
    out = []
    for e in pending:
        fmt = lines.get(e.kind)
        made = fmt(session, e) if fmt else None
        if made is None:
            out.append(e)
            continue
        out.append(Event(e.kind, {**e.data, "feed": _add_row(session, e.kind, made)}))
    for follow_ups in features.parts(session, "feed_follow_ups"):
        for kind, data, made in follow_ups(session, pending):
            out.append(Event(kind, {**data, "feed": _add_row(session, kind, made)}))
    session.info[PENDING] = out


def topic(db: Session) -> str | None:
    """The room topic, from the first feature that has one (Resources: the levels)."""
    for make in features.parts(db, "room_topic"):
        return make(db)
    return None
