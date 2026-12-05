"""How Rentals reads in the COMMONS room, and the reminder to give a thing back.

One line when something is booked, changed, given back or cancelled, with the
note and (vehicles) where the member is going: there are no private bookings, so
others can ask for an errand or come along. If someone still has the thing when
a booking starts, the line says so.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base.community import timezone
from app.base.events import Event
from app.base.models import Member
from app.base.textfmt import when_range
from app.i18n import en
from app.notifications.feed import who
from app.rentals.models import Booking


def _details(b: Booking) -> str:
    """ ", going to town (bring bags)": where to (vehicles) and the note, if given."""
    out = en.FEED_GOING_TO.format(destination=b.destination) if b.destination else ""
    return out + (en.FEED_NOTE.format(note=b.note) if b.note else "")


def _still_with(db: Session, e: Event) -> str:
    holders = [db.get(Booking, i) for i in e.data.get("still_with") or ()]
    names = [who(h.member) for h in holders if h is not None]
    return en.FEED_STILL_WITH.format(who=", ".join(names)) if names else ""


def _booking_item(db: Session, e: Event) -> dict[str, Any] | None:
    b = db.get(Booking, e.data["booking_id"])
    if b is None:
        return None
    tz = timezone(db)
    args = {"who": who(b.member), "name": b.bookable.name}
    when = when_range(b.starts_at, b.ends_at, tz)
    actor = b.member_id
    if e.kind == "booking.created":
        summary = en.FEED_BOOKED.format(**args, when=when, details=_details(b))
        summary += _still_with(db, e)
    elif e.kind == "booking.changed":
        actor = e.data.get("changed_by") or b.member_id
        if e.data.get("by_admin"):
            summary = en.FEED_BOOKING_CHANGED_ADMIN.format(
                **args, admin=who(db.get(Member, actor)), when=when, details=_details(b)
            )
        else:
            summary = en.FEED_BOOKING_CHANGED.format(**args, when=when, details=_details(b))
        summary += _still_with(db, e)
    elif e.kind == "booking.returned":
        if e.data.get("late"):
            due = when_range(b.ends_at, None, tz).removeprefix("from ")
            summary = en.FEED_RETURNED_LATE.format(**args, when=due)
        else:
            summary = en.FEED_RETURNED.format(**args)
    elif e.data.get("by_admin"):
        actor = b.cancelled_by
        summary = en.FEED_BOOKING_CANCELLED_ADMIN.format(
            **args,
            admin=who(db.get(Member, b.cancelled_by) if b.cancelled_by else None),
            when=when,
            reason=b.cancel_reason or "",
        )
    else:
        actor = b.cancelled_by
        summary = en.FEED_BOOKING_CANCELLED.format(**args, when=when)
    return {"member_id": actor, "summary": summary, "booking_id": b.id}


def _overdue_item(db: Session, e: Event) -> dict[str, Any] | None:
    """A reminder to give a thing back (app/rentals/reminders.py): a private message."""
    b = db.get(Booking, e.data["booking_id"])
    if b is None or b.ends_at is None:
        return None
    tz = timezone(db)
    following = db.scalars(
        select(Booking)
        .where(
            Booking.bookable_id == b.bookable_id,
            Booking.cancelled_at.is_(None),
            Booking.starts_at > b.starts_at,
        )
        .order_by(Booking.starts_at)
        .limit(1)
    ).first()
    nxt = ""
    if following is not None:
        nxt = en.REMINDER_NEXT.format(
            who=who(following.member),
            when=when_range(following.starts_at, None, tz).removeprefix("from "),
        )
    name = b.bookable.name
    return {
        "member_id": None,
        "summary": en.REMINDER_OVERDUE.format(
            name=name,
            due=when_range(b.ends_at, None, tz).removeprefix("from "),
            next=nxt,
            lower=name.lower(),
        ),
        "booking_id": b.id,
        "due_at": e.data["due_at"],
        "to": b.member.matrix_user_id,
    }


LINES = {
    "booking.created": _booking_item,
    "booking.changed": _booking_item,
    "booking.returned": _booking_item,
    "booking.cancelled": _booking_item,
    "booking.overdue": _overdue_item,
}
