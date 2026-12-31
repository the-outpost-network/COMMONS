"""What COMMONS tells people about events.

| When | Who is told |
|---|---|
| It is created | everyone invited; if that is every member, also the COMMONS room, once |
| Someone is invited later | that person |
| Days before, once | everyone invited who hasn't answered |
| Hours before the start | everyone who said yes or maybe |
| Someone's yes or maybe turns into a no in the last day | the host |
| The time or the place changed | everyone who answered or has their invitation: old and new |
| Something else changed | the host, if someone else changed it |
| It is cancelled | the host, and everyone but those who said no, with the reason |

Nobody hears of what they did themselves (`events._tell`). A message is read again
when it goes out: once the event is over, or was cancelled after a change, it is
dropped. An invitation, and asking again, is also dropped once its person has answered.
What comes with time is queued by app/events/reminders.py.

An invitation is answered in words, or with one tap on an emoji under it. Reactions
aren't encrypted, but who comes is no secret: every member sees it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import community, decision_log, members
from app.base.events import Event as BusEvent
from app.base.models import Space, User, utcnow
from app.events import events
from app.events.chat import with_guests
from app.events.models import MAYBE, NO, YES, Event
from app.i18n import en
from app.notifications import feed
from app.notifications.feed import RoomLine
from app.notifications.models import Notification
from app.notifications.outbox import DROP


def _name(db: Session, user_id: int | None) -> str:
    return members.member_name(db.get(User, user_id)) if user_id else en.EVENT_SOMEONE


def _event(db: Session, n: Notification, now: datetime) -> Event | None:
    event = db.get(Event, n.subject_id)
    return None if event is None or events.is_over(db, event, now) else event


# --- the invitation --------------------------------------------------------------------

# What to tap under an invitation.
KEYS = {"\u2705": YES, "\U0001f914": MAYBE, "\u274c": NO}  # ✅ 🤔 ❌


def _news(db: Session, event: Event, tz: ZoneInfo, text: str = en.EVENT_NEW_FACTS) -> str:
    """The event: who, what, when, where, and what happens there."""
    said = text.format(
        who=members.member_name(event.host),
        title=event.title,
        when=events.when(event.starts_at, event.ends_at, tz),
        where=events.where(event.space, event.call_link),
    )
    if event.agenda:
        said += "\n" + en.EVENT_CHAT_AGENDA.format(text=event.agenda)
    if event.max_people is not None:
        said += "\n" + en.EVENT_CHAT_PLACES.format(n=event.max_people)
    return said


def _how(event: Event) -> str:
    return en.EVENT_INVITED_HOW_GUESTS if event.guests_allowed else en.EVENT_INVITED_HOW


def _unanswered(db: Session, n: Notification, now: datetime) -> Event | None:
    """The event, if the person can still answer it and hasn't."""
    event = _event(db, n, now)
    if event is None or not events.may_answer(event, n.user, now):
        return None
    return event if events.answer_of(event, n.user) is None else None


def invited(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    event = _unanswered(db, n, now)
    if event is None:
        return DROP
    return {"facts": f"{_news(db, event, tz)}\n{_how(event)}", "keys": list(KEYS)}


def asked_again(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    event = _unanswered(db, n, now)
    if event is None or events.is_full(event):
        return DROP
    facts = f"{_news(db, event, tz, en.EVENT_ASKED_AGAIN_FACTS)}\n{_how(event)}"
    return {"facts": facts, "keys": list(KEYS)}


def tap(
    db: Session,
    member: User,
    message: Notification,
    key: str,
    *,
    signer: decision_log.Signer,
    now: datetime,
    tz: ZoneInfo,
) -> str | None:
    """An emoji tapped under a message that asks if the member comes (app/notifications/taps.py)."""
    said = KEYS.get(key.replace("\ufe0f", ""))
    event = db.get(Event, message.subject_id)
    if said is None or event is None:
        return None
    try:
        given = events.answer(db, member, event, said, now=now)
    except events.EventError as e:
        db.rollback()
        return str(e)
    db.commit()
    reply = en.EVENT_TAPPED.format(
        title=event.title, answer=en.EVENT_ANSWERS[given.answer], guests=with_guests(given)
    )
    if said == YES and event.guests_allowed:
        reply += " " + en.EVENT_TAPPED_GUESTS
    return reply


# --- shortly before the start -----------------------------------------------------------


def soon(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    """The reminder, if the event still starts then and its person may still come."""
    event = _event(db, n, now)
    if event is None or event.is_cancelled or event.starts_at <= now:
        return DROP
    mine = events.answer_of(event, n.user)
    if mine is None or mine.answer == NO:
        return DROP
    if event.starts_at.isoformat() != n.details["starts_at"]:
        return DROP
    facts = _news(db, event, tz, en.EVENT_SOON_FACTS) + "\n"
    if event.host_id == n.user_id:
        return {"facts": facts + en.EVENT_SOON_HOST.format(n=events.headcount(event))}
    if mine.answer == MAYBE:
        return {"facts": facts + en.EVENT_SOON_MAYBE, "keys": list(KEYS)}
    return {"facts": facts + en.EVENT_SOON_YES.format(guests=with_guests(mine))}


def dropped_out(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    """To the host: someone isn't coming after all. Only the latest news about them."""
    event = _event(db, n, now)
    if event is None or event.is_cancelled or event.starts_at <= now:
        return DROP
    who = n.details["by"]
    theirs = next((a for a in event.answers if a.user_id == who), None)
    newer = db.scalar(
        select(Notification.id)
        .where(
            Notification.kind == n.kind,
            Notification.subject_kind == n.subject_kind,
            Notification.subject_id == n.subject_id,
            Notification.details["by"].as_integer() == who,
            Notification.id > n.id,
        )
        .limit(1)
    )
    if theirs is None or theirs.answer != NO or newer is not None:
        return DROP
    text = en.EVENT_DROPPED_OUT if n.details["was"] == YES else en.EVENT_DROPPED_OUT_MAYBE
    facts = text.format(
        who=_name(db, who),
        title=event.title,
        when=events.when(event.starts_at, event.ends_at, tz),
        n=events.headcount(event),
    )
    if n.details["guests"]:
        facts += " " + en.EVENT_DROPPED_OUT_GUESTS.format(n=n.details["guests"])
    return {"facts": facts}


# --- after a change --------------------------------------------------------------------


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
    old_place = events.where(old_space, was["call_link"])
    new_place = events.where(event.space, event.call_link)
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
    if mine is None and events.may_answer(event, n.user, now):
        return {
            "facts": "\n".join([*facts, en.EVENT_CHAT_NOT_ANSWERED, _how(event)]),
            "keys": list(KEYS),
        }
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


MESSAGES = {
    events.INVITED: invited,
    events.ASKED_AGAIN: asked_again,
    events.SOON: soon,
    events.DROPPED_OUT: dropped_out,
    events.CHANGED: changed,
    events.CANCELLED: cancelled,
}
TAPS = dict.fromkeys((events.INVITED, events.ASKED_AGAIN, events.SOON, events.CHANGED), tap)


# --- the COMMONS room ------------------------------------------------------------------


def _announcement(db: Session, event: Event) -> dict[str, Any] | None:
    """The room hears only of an event that is for every member."""
    if event.is_cancelled or event.invites:
        return None
    return {"facts": f"{_news(db, event, community.timezone(db))}\n{en.EVENT_ROOM_HOW}"}


def _created_line(db: Session, e: BusEvent) -> dict[str, Any] | None:
    return _announcement(db, db.get(Event, e.data["event_id"]))


def _keep_up(db: Session, e: BusEvent) -> None:
    """An announcement waiting for the quiet hours to end says what is true by then; it
    goes if the event was cancelled. Nothing more is posted."""
    event = db.get(Event, e.data["event_id"])
    waiting = feed.latest(db, "event.created", ("event", event.id))
    if waiting is None or waiting.send_at <= utcnow():
        return
    now_true = _announcement(db, event)
    if now_true is None:
        db.delete(waiting)
    else:
        waiting.details = now_true


LINES = {
    "event.created": RoomLine(("event", "event_id"), _created_line),
    "event.changed": RoomLine(("event", "event_id"), _keep_up),
    "event.cancelled": RoomLine(("event", "event_id"), _keep_up),
}
