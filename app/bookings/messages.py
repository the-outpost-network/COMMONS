"""The facts of the booking messages COMMONS writes (`app.notifications.outbox`).

`booking.moved`: the board put a member's people somewhere else. Where they slept
before can't be read back, so the booking keeps it in the notification's details.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base.models import User
from app.bookings import bookings
from app.bookings.models import Booking
from app.i18n import en
from app.notifications import outbox
from app.notifications.models import Notification
from app.notifications.outbox import DROP


def moved(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = db.get(Booking, n.subject_id)
    if booking is None or not booking.holds_places or booking.leaves_on <= bookings.today(db):
        return DROP
    by = db.get(User, n.details.get("by") or 0)
    return {
        "facts": en.BOOKING_MOVED_FACTS.format(
            by=outbox.display_name(by),
            arrives=booking.arrives_on,
            leaves=booking.leaves_on,
            before=n.details.get("before") or "",
            now=", ".join(bookings.place_name(p) for p in booking.places),
        )
    }


MESSAGES = {bookings.MOVED: moved}
