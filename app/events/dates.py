"""Events in the calendar: on the web for everyone, and on a member's own phone.

The web calendar shows every event that isn't cancelled, on each day it touches. The
phone link has the events the member is invited to, with their own answer in the
title, and leaves out those they said no to. Whatever changes is right the next time
the phone asks; a cancelled event is simply no longer there.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base import community, members
from app.base.features import AllDayEntry, CalendarSource, DayLine, TimedEntry
from app.base.models import User, utcnow
from app.events import events
from app.events.models import NO, YES, Event
from app.i18n import en

DAY = timedelta(days=1)


def _midnight(day: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time(), tz)


def _days(event: Event, tz: ZoneInfo) -> tuple[date, date]:
    """The first and the last day it touches; an end at midnight belongs to the day before."""
    first = event.starts_at.astimezone(tz).date()
    if event.ends_at is None:
        return first, first
    return first, (event.ends_at - timedelta(microseconds=1)).astimezone(tz).date()


def _whole_days(event: Event, tz: ZoneInfo) -> bool:
    """From midnight to midnight; 23:59 is how some people write that."""
    if event.ends_at is None or event.starts_at.astimezone(tz).time() != time():
        return False
    return event.ends_at.astimezone(tz).time() in (time(), time(23, 59))


# --- the web calendar ----------------------------------------------------------------


def _times(event: Event, day: date, tz: ZoneInfo) -> tuple[str, str]:
    """Its time on this day, in full and short: "20:00 to 22:00" and "20:00"."""
    first, last = _days(event, tz)
    if _whole_days(event, tz) or first < day < last:
        return en.CAL_ALL_DAY, en.CAL_ALL_DAY
    start = f"{event.starts_at.astimezone(tz):%H:%M}"
    if event.ends_at is None:
        return start, start
    end = f"{event.ends_at.astimezone(tz):%H:%M}"
    if first == last:
        return f"{start}\u2013{end}", start
    if day == first:
        return en.CAL_FROM.format(time=start), start
    until = en.CAL_UNTIL.format(time=end)
    return until, until


def _line(event: Event, day: date, member: User, tz: ZoneInfo) -> DayLine:
    full, short = _times(event, day, tz)
    coming = events.coming_text(event)
    details = [events.place(event), coming]
    mine = events.answer_of(event, member)
    if mine is not None:
        details.append(en.EVENTS_YOU_SAID.format(answer=en.EVENT_ANSWERS[mine.answer].lower()))
    return DayLine(
        text=f"{full} {event.title}",
        short=f"{short} {event.title}",
        sub=coming,
        details=tuple(details),
        href=f"/events/{event.id}",
    )


def calendar_days(db: Session, member: User, first: date, last: date) -> dict[date, list[DayLine]]:
    tz = community.timezone(db)
    found: dict[date, list[DayLine]] = {}
    for event in events.between(db, _midnight(first, tz), _midnight(last + DAY, tz)):
        starts, ends = _days(event, tz)
        day = max(starts, first)
        while day <= min(ends, last):
            found.setdefault(day, []).append(_line(event, day, member, tz))
            day += DAY
    return found


# --- the phone -------------------------------------------------------------------------


def _entry(event: Event, member: User, tz: ZoneInfo, now: datetime) -> AllDayEntry | TimedEntry:
    mine = events.answer_of(event, member)
    open_ = events.may_answer(event, member, now)
    title = event.title
    if mine is not None:
        title = en.ICS_EVENT_ANSWERED.format(answer=en.EVENT_ANSWERS[mine.answer], title=title)
    elif open_:
        title = en.ICS_EVENT_OPEN.format(title=title)
    about = [en.EVENTS_HOST.format(who=members.member_name(event.host))]
    if event.call_link:
        about.append(en.ICS_EVENT_CALL.format(link=event.call_link))
    if event.agenda:
        about.append(event.agenda)
    if not open_:
        link_text = en.ICS_EVENT_SEE
    else:
        link_text = en.ICS_EVENT_CHANGE if mine is not None else en.ICS_EVENT_ANSWER
    shared = {
        "uid": f"event-{event.id}",
        "summary": title,
        "description": "\n".join(about),
        # Its own changes have no time of their own, and an answer changes the title too.
        "changed": None,
        "location": event.space.name if event.space is not None else event.call_link,
        "link": (link_text, f"/events/{event.id}"),
    }
    if _whole_days(event, tz):
        first, last = _days(event, tz)
        return AllDayEntry(first=first, last=last, **shared)
    busy = mine is not None and mine.answer == YES
    return TimedEntry(starts=event.starts_at, ends=event.ends_at, busy=busy, **shared)


def phone_entries(db: Session, member: User, since: date) -> list[AllDayEntry | TimedEntry]:
    """The events the member is invited to, without those they said no to."""
    tz, now = community.timezone(db), utcnow()
    out = []
    for event in events.between(db, _midnight(since, tz)):
        mine = events.answer_of(event, member)
        if events.is_invited(event, member) and (mine is None or mine.answer != NO):
            out.append(_entry(event, member, tz, now))
    return out


CALENDAR = CalendarSource(
    key="events",
    label=en.EVENTS_NAV,
    nothing=en.EVENTS_NONE_THAT_DAY,
    days=calendar_days,
    phone=phone_entries,
)
