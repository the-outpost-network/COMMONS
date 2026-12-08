"""How Rentals reads in the COMMONS room.

One line when something is rented, changed, given back or cancelled, with the
note and (vehicles) where the member is going: there are no private rentals, so
others can ask for an errand or come along.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.base.community import timezone
from app.base.events import Event
from app.base.models import User
from app.base.textfmt import when_range
from app.i18n import en
from app.notifications.feed import who
from app.rentals.models import Rental


def _details(b: Rental) -> str:
    """ ", going to town (bring bags)": where to (vehicles) and the note, if given."""
    out = en.FEED_GOING_TO.format(destination=b.destination) if b.destination else ""
    return out + (en.FEED_NOTE.format(note=b.note) if b.note else "")


def _rental_item(db: Session, e: Event) -> dict[str, Any] | None:
    b = db.get(Rental, e.data["rental_id"])
    if b is None:
        return None
    tz = timezone(db)
    args = {"who": who(b.member), "name": b.rentable.name}
    when = when_range(b.starts_at, b.ends_at, tz)
    actor = b.user_id
    if e.kind == "rental.created":
        summary = en.FEED_RENTED.format(**args, when=when, details=_details(b))
    elif e.kind == "rental.changed":
        actor = e.data.get("changed_by") or b.user_id
        if e.data.get("by_admin"):
            summary = en.FEED_RENTAL_CHANGED_ADMIN.format(
                **args, admin=who(db.get(User, actor)), when=when, details=_details(b)
            )
        else:
            summary = en.FEED_RENTAL_CHANGED.format(**args, when=when, details=_details(b))
    elif e.kind == "rental.returned":
        summary = en.FEED_RETURNED.format(**args)
    elif e.data.get("by_admin"):
        actor = b.cancelled_by
        summary = en.FEED_RENTAL_CANCELLED_ADMIN.format(
            **args,
            admin=who(db.get(User, b.cancelled_by) if b.cancelled_by else None),
            when=when,
            reason=b.cancel_reason or "",
        )
    else:
        actor = b.cancelled_by
        summary = en.FEED_RENTAL_CANCELLED.format(**args, when=when)
    return {"member_id": actor, "summary": summary, "rental_id": b.id}


LINES = {
    "rental.created": _rental_item,
    "rental.changed": _rental_item,
    "rental.returned": _rental_item,
    "rental.cancelled": _rental_item,
}
