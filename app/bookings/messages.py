"""The facts of the booking messages COMMONS writes (`app.notifications.outbox`).

Each is read when it goes out, so it says how the stay is then, and a message that
is no longer news is dropped: a request someone already answered, a stay cancelled
in the meantime. What can't be read back (where they slept before a move, the stay
before a change) the booking keeps in the notification's details.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base.models import User
from app.bookings import bookings, checklists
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


def _booking(db: Session, n: Notification) -> Booking | None:
    booking = db.get(Booking, n.subject_id)
    if booking is None or booking.leaves_on <= bookings.today(db):
        return None
    return booking


def _who(db: Session, user_id: int | None) -> str:
    return outbox.display_name(db.get(User, user_id or 0))


def _note(booking: Booking) -> str:
    return booking.note or en.BOOKING_NO_NOTE


def requested(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = _booking(db, n)
    if booking is None or not booking.holds_places or booking.confirmed_at is not None:
        return DROP
    member, stay = outbox.display_name(booking.member), bookings.stay_text(booking)
    if n.details.get("before"):
        return {
            "facts": en.BOOKING_REQUEST_CHANGED_FACTS.format(
                member=member, before=n.details["before"], stay=stay, note=_note(booking)
            )
        }
    return {
        "facts": en.BOOKING_REQUESTED_FACTS.format(member=member, stay=stay, note=_note(booking))
    }


def still_waiting(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = _booking(db, n)
    if booking is None or not booking.holds_places or booking.confirmed_at is not None:
        return DROP
    return {
        "facts": en.BOOKING_STILL_WAITING_FACTS.format(
            member=outbox.display_name(booking.member),
            days=(now - booking.created_at).days,
            stay=bookings.stay_text(booking),
        )
    }


def changed(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = _booking(db, n)
    if booking is None or not booking.is_confirmed:
        return DROP
    return {
        "facts": en.BOOKING_CHANGED_FACTS.format(
            member=outbox.display_name(booking.member),
            before=n.details.get("before") or "",
            stay=bookings.stay_text(booking),
        )
    }


def cancelled(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = _booking(db, n)
    if booking is None or booking.cancelled_at is None:
        return DROP
    return {
        "facts": en.BOOKING_CANCELLED_FACTS.format(
            member=outbox.display_name(booking.member), before=n.details.get("before") or ""
        )
    }


def yours_changed(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = _booking(db, n)
    if booking is None or not booking.holds_places:
        return DROP
    state = "confirmed" if booking.is_confirmed else "request"
    return {
        "facts": en.BOOKING_YOURS_CHANGED_FACTS[state].format(
            by=_who(db, n.details.get("by")),
            before=n.details.get("before") or "",
            stay=bookings.stay_text(booking),
            note_before=n.details.get("note") or en.BOOKING_NO_NOTE,
            note=_note(booking),
        )
    }


def yours_cancelled(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = db.get(Booking, n.subject_id)
    if booking is None or booking.cancelled_at is None:
        return DROP
    return {
        "facts": en.BOOKING_YOURS_CANCELLED_FACTS.format(
            by=_who(db, n.details.get("by")), before=n.details.get("before") or ""
        )
    }


def confirmed(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = _booking(db, n)
    if booking is None or not booking.is_confirmed:
        return DROP
    return {
        "facts": en.BOOKING_CONFIRMED_FACTS.format(
            by=_who(db, n.details.get("by")), stay=bookings.stay_text(booking)
        )
    }


def declined(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = db.get(Booking, n.subject_id)
    if booking is None or booking.declined_at is None:
        return DROP
    return {
        "facts": en.BOOKING_DECLINED_FACTS.format(
            by=_who(db, n.details.get("by")),
            stay=bookings.stay_text(booking),
            reason=booking.decline_reason or "",
        )
    }


def answered(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = db.get(Booking, n.subject_id)
    text = en.BOOKING_ANSWERED_FACTS.get(n.details.get("answer", ""))
    if booking is None or text is None:
        return DROP
    return {
        "facts": text.format(
            by=_who(db, n.details.get("by")),
            member=outbox.display_name(booking.member),
            stay=bookings.stay_text(booking),
            reason=booking.decline_reason or "",
        )
    }


def booked_for(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = _booking(db, n)
    if booking is None or not booking.holds_places:
        return DROP
    state = "confirmed" if booking.is_confirmed else "request"
    return {
        "facts": en.BOOKING_BOOKED_FOR_FACTS[state].format(
            by=_who(db, n.details.get("by")), stay=bookings.stay_text(booking)
        )
    }


def soon(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = _booking(db, n)
    if booking is None or not booking.is_confirmed or booking.arrived_at is not None:
        return DROP
    return {
        "facts": en.BOOKING_SOON_FACTS.format(
            days=(booking.arrives_on - bookings.today(db, now)).days,
            stay=bookings.stay_text(booking),
            checklist=checklists.text_for_stay(db, booking, "arriving"),
        )
    }


def leaving(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    booking = _booking(db, n)
    if booking is None or not booking.is_confirmed or booking.left_at is not None:
        return DROP
    return {
        "facts": en.BOOKING_LEAVING_FACTS.format(
            leaves=booking.leaves_on,
            checklist=checklists.text_for_stay(db, booking, "leaving"),
        )
    }


MESSAGES = {
    bookings.MOVED: moved,
    bookings.REQUESTED: requested,
    bookings.STILL_WAITING: still_waiting,
    bookings.CHANGED: changed,
    bookings.CANCELLED: cancelled,
    bookings.CONFIRMED: confirmed,
    bookings.DECLINED: declined,
    bookings.ANSWERED: answered,
    bookings.BOOKED_FOR: booked_for,
    bookings.SOON: soon,
    bookings.LEAVING: leaving,
    bookings.YOURS_CHANGED: yours_changed,
    bookings.YOURS_CANCELLED: yours_cancelled,
}
