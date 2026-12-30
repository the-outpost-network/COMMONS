"""What COMMONS tells people about an event they answered, or host.

| When | Who is told |
|---|---|
| The time or the place changed | everyone who answered, with the old and the new |
| Something else changed | the host, if someone else changed it |
| It is cancelled | everyone who said yes or maybe, and the host, with the reason |

Nobody hears of what they did themselves (`events._tell`). A message is read again
when it goes out: once the event is over, or was cancelled after a change, it is
dropped.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base import members
from app.base.models import Space, User
from app.events import events
from app.events.models import Event
from app.i18n import en
from app.notifications.models import Notification
from app.notifications.outbox import DROP


def _name(db: Session, user_id: int | None) -> str:
    return members.member_name(db.get(User, user_id)) if user_id else en.EVENT_SOMEONE


def _place(space: Space | None, link: str | None) -> str:
    parts = [space.name] if space is not None else []
    if link:
        parts.append(en.EVENT_CALL_AT.format(link=link))
    return ", ".join(parts)


def _event(db: Session, n: Notification, now: datetime) -> Event | None:
    event = db.get(Event, n.subject_id)
    return None if event is None or events.is_over(db, event, now) else event


def changed(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    event = _event(db, n, now)
    if event is None or event.is_cancelled:
        return DROP
    was = n.details["before"]
    starts = datetime.fromisoformat(was["starts_at"])
    ends = datetime.fromisoformat(was["ends_at"]) if was["ends_at"] else None
    old_when, new_when = (
        events.when(starts, ends, tz),
        events.when(event.starts_at, event.ends_at, tz),
    )
    old_space = db.get(Space, was["space_id"]) if was["space_id"] else None
    old_place = _place(old_space, was["call_link"])
    new_place = _place(event.space, event.call_link)
    facts = [en.EVENT_CHANGED_FACTS.format(by=_name(db, n.details.get("by")), title=event.title)]
    if was["title"] != event.title:
        facts.append(en.EVENT_CHANGED_TITLE.format(old=was["title"], new=event.title))
    if old_when != new_when:
        facts.append(en.EVENT_CHANGED_WHEN.format(old=old_when, new=new_when))
    else:
        facts.append(en.EVENT_SAME_WHEN.format(when=new_when))
    if old_place != new_place:
        facts.append(en.EVENT_CHANGED_WHERE.format(old=old_place, new=new_place))
    else:
        facts.append(en.EVENT_SAME_WHERE.format(where=new_place))
    mine = next((a for a in event.answers if a.user_id == n.user_id), None)
    if mine is not None and event.starts_at > now:
        facts.append(en.EVENT_YOUR_ANSWER.format(answer=en.EVENT_ANSWERS[mine.answer]))
    return {"facts": "\n".join(facts)}


def cancelled(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    event = _event(db, n, now)
    if event is None or not event.is_cancelled:
        return DROP
    return {
        "facts": en.EVENT_CANCELLED_FACTS.format(
            by=_name(db, event.cancelled_by),
            title=event.title,
            when=events.when(event.starts_at, event.ends_at, tz),
            reason=event.cancel_reason,
        )
    }


MESSAGES = {events.CHANGED: changed, events.CANCELLED: cancelled}
