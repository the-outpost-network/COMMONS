"""COMMONS asks whether a member has arrived, and whether they have left.

Members don't announce themselves. On the day a confirmed stay begins, from the
community's `asks_at` time (19:00 by default), COMMONS asks the member in their
private chat whether they have arrived, unless they already said so; on the day it
ends, whether they have left. They answer in their own words and the chat writes
it down (`bookings.arrive`, `bookings.leave`). Without an answer the planned days
count.

Each question is a notification (`app.notifications.outbox`), queued once per stay
by a background check, so quiet hours apply: a question due at 23:00 goes out the
next morning. A question still due from the day before is asked too, so a box that
was off in the evening catches up; older ones are no longer news.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.base import community, features
from app.base.models import utcnow
from app.bookings import bookings, reminders
from app.bookings.models import Booking
from app.i18n import en
from app.notifications import outbox
from app.notifications.models import Notification
from app.notifications.outbox import DROP

log = logging.getLogger("commons.bookings.arrivals")

ARRIVED = "booking.arrived"
LEFT = "booking.left"


def _asks_from(db: Session, day: date) -> datetime:
    hours, minutes = (int(x) for x in bookings.settings(db).asks_at.split(":"))
    local = datetime.combine(day, time(hours, minutes), community.timezone(db))
    return local.astimezone(UTC)


def _confirmed_stays(db: Session):
    return (
        select(Booking)
        .where(Booking.user_id.is_not(None))
        .where(Booking.confirmed_at.is_not(None))
        .where(Booking.cancelled_at.is_(None), Booking.declined_at.is_(None))
        .where(Booking.left_at.is_(None))
    )


def to_ask(db: Session, now: datetime) -> list[tuple[str, Booking]]:
    """The questions due now: whether they arrived, whether they left."""
    today = bookings.today(db, now)
    due = []
    for day in (today - timedelta(days=1), today):
        if now < _asks_from(db, day):
            continue
        for booking in db.scalars(
            _confirmed_stays(db).where(Booking.arrives_on == day, Booking.arrived_at.is_(None))
        ):
            due.append((ARRIVED, booking))
        for booking in db.scalars(_confirmed_stays(db).where(Booking.leaves_on == day)):
            due.append((LEFT, booking))
    return due


def queue_due(db: Session, now: datetime | None = None) -> int:
    """Queue each question that is due and not asked yet; returns how many. Commits."""
    now = now or utcnow()
    queued = 0
    for kind, booking in to_ask(db, now):
        subject = ("booking", booking.id)
        if not outbox.exists(db, kind, subject=subject):
            outbox.queue(db, kind, user=booking.user_id, subject=subject, now=now)
            queued += 1
    db.commit()
    return queued


def _stay(booking: Booking) -> dict[str, Any]:
    return {
        "arrives": booking.arrives_on,
        "leaves": booking.leaves_on,
        "people": booking.people,
        "where": ", ".join(bookings.place_name(p) for p in booking.places),
    }


def arrived_message(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = db.get(Booking, n.subject_id)
    if booking is None or not booking.holds_places or booking.arrived_at or booking.left_at:
        return DROP
    return {"facts": en.BOOKING_ARRIVED_FACTS.format(**_stay(booking))}


def left_message(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = db.get(Booking, n.subject_id)
    if booking is None or not booking.holds_places or booking.left_at:
        return DROP
    return {"facts": en.BOOKING_LEFT_FACTS.format(**_stay(booking))}


MESSAGES = {ARRIVED: arrived_message, LEFT: left_message}


def _check(sm: sessionmaker[Session]) -> int:
    """The questions, and the reminders (`app.bookings.reminders`)."""
    with sm() as db:
        asked = queue_due(db)
    with sm() as db:
        reminded = reminders.queue_due(db, utcnow())
        db.commit()
    return asked + reminded


async def run_forever(sm: sessionmaker[Session], every_seconds: float) -> None:
    """Background loop started by the app's lifespan; one app worker, so one loop."""
    while True:
        if await run_in_threadpool(features.is_on_now, sm, "bookings"):
            try:
                queued = await run_in_threadpool(_check, sm)
                if queued:
                    log.info("queued %d booking question(s) or reminder(s)", queued)
            except Exception:
                log.exception("booking questions and reminders failed")
        await asyncio.sleep(every_seconds)
