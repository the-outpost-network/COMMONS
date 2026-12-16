"""The booking messages that come with time, not with a change.

- A request nobody has answered after `reminds_board_after_days`: everyone who may
  confirm hears of it once more.
- `tells_before_arrival_days` before a confirmed stay begins: the member hears where
  they sleep, with the checklist for arriving.
- The day before leaving: the member gets the checklist for leaving.
- Once a week, on `weekly_post_on`: the COMMONS room hears who is on the property in
  the next 7 days, with only what every member may see.

The same background check as the arrival questions (`app.bookings.arrivals`) queues
them; each is queued once, so a restart sends nothing twice, and quiet hours apply.
Whether it is still news is decided when it goes out (`app.bookings.messages`).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import members
from app.bookings import bookings, presence, who_is_here
from app.bookings.models import Booking
from app.bookings.permissions import CONFIRM_BOOKINGS
from app.i18n import en
from app.notifications import outbox

WEEK = "booking.week"
WEEK_DAYS = 7


def _confirmed(today):
    return (
        select(Booking)
        .where(Booking.user_id.is_not(None))
        .where(Booking.confirmed_at.is_not(None))
        .where(Booking.cancelled_at.is_(None), Booking.declined_at.is_(None))
        .where(Booking.left_at.is_(None), Booking.leaves_on > today)
    )


def _once(db: Session, kind: str, booking: Booking, user_id: int, now: datetime) -> int:
    subject = ("booking", booking.id)
    if outbox.exists(db, kind, user_id=user_id, subject=subject):
        return 0
    outbox.queue(db, kind, user=user_id, subject=subject, now=now)
    return 1


def _still_waiting(db: Session, now: datetime) -> int:
    after = timedelta(days=bookings.settings(db).reminds_board_after_days)
    board = members.who_may(db, CONFIRM_BOOKINGS)
    queued = 0
    for booking in bookings.requests(db):
        if booking.created_at > now - after:
            continue
        for confirmer in board:
            if confirmer.id != booking.user_id:
                queued += _once(db, bookings.STILL_WAITING, booking, confirmer.id, now)
    return queued


def _before_arrival(db: Session, now: datetime) -> int:
    today = bookings.today(db, now)
    ahead = timedelta(days=bookings.settings(db).tells_before_arrival_days)
    soon = _confirmed(today).where(
        Booking.arrived_at.is_(None),
        Booking.arrives_on > today,
        Booking.arrives_on <= today + ahead,
    )
    return sum(_once(db, bookings.SOON, b, b.user_id, now) for b in db.scalars(soon))


def _before_leaving(db: Session, now: datetime) -> int:
    today = bookings.today(db, now)
    leaving = _confirmed(today).where(
        Booking.leaves_on == today + timedelta(days=1), Booking.arrives_on <= today
    )
    return sum(_once(db, bookings.LEAVING, b, b.user_id, now) for b in db.scalars(leaving))


def week_facts(db: Session, first, last) -> str:
    """Who is on the property from `first` to `last`, as every member may see it."""
    stays = presence.stays(db, first, last, None)
    if not stays:
        return en.BOOKING_WEEK_NOBODY.format(first=first, last=last)
    lines = [
        en.CHAT_HERE_STAY.format(
            line=who_is_here.describe(h), days=en.HERE_FROM_TO.format(first=h.first, last=h.last)
        )
        for h in stays
    ]
    return en.BOOKING_WEEK_FACTS.format(first=first, last=last, who="\n".join(lines))


def _weekly(db: Session, now: datetime) -> int:
    weekday = bookings.settings(db).weekly_post_on
    today = bookings.today(db, now)
    if weekday is None or today.weekday() != weekday:
        return 0
    subject = ("week", today.toordinal())
    if outbox.exists(db, WEEK, subject=subject):
        return 0
    facts = week_facts(db, today, today + timedelta(days=WEEK_DAYS - 1))
    outbox.queue(db, WEEK, subject=subject, details={"facts": facts}, now=now)
    return 1


def queue_due(db: Session, now: datetime) -> int:
    """Queue every reminder that is due and not queued yet; the caller commits."""
    return (
        _still_waiting(db, now)
        + _before_arrival(db, now)
        + _before_leaving(db, now)
        + _weekly(db, now)
    )
