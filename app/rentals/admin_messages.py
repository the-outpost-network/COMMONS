"""The member hears when an admin changed or cancelled their rental.

Queued by `rentals.change` and `rentals.admin_cancel` (`app.notifications.outbox`),
never when the admin's own rental. Read again when it goes out: a change to a
rental cancelled meanwhile says nothing.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base.models import User
from app.base.textfmt import when_range
from app.i18n import en
from app.notifications import outbox
from app.notifications.models import Notification
from app.notifications.outbox import DROP
from app.rentals import rentals
from app.rentals.feed_lines import details
from app.rentals.models import Rental


def _by(db: Session, n: Notification) -> str:
    return outbox.display_name(db.get(User, n.details.get("by") or 0))


def _was(old: dict, tz: ZoneInfo) -> str:
    """The rental as it was before the change."""
    starts = datetime.fromisoformat(old["starts_at"])
    ends = datetime.fromisoformat(old["ends_at"]) if old.get("ends_at") else None
    text = when_range(starts, ends, tz)
    if old.get("destination"):
        text += en.FEED_GOING_TO.format(destination=old["destination"])
    if old.get("note"):
        text += en.FEED_NOTE.format(note=old["note"])
    return text


def changed(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    rental = db.get(Rental, n.subject_id)
    if rental is None or rental.cancelled_at is not None:
        return DROP
    return {
        "facts": en.RENTAL_CHANGED_BY_ADMIN_FACTS.format(
            by=_by(db, n),
            name=rental.rentable.name,
            before=_was(n.details.get("old") or {}, tz),
            now=when_range(rental.starts_at, rental.ends_at, tz) + details(rental),
        )
    }


def cancelled(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    rental = db.get(Rental, n.subject_id)
    if rental is None or rental.cancelled_at is None:
        return DROP
    return {
        "facts": en.RENTAL_CANCELLED_BY_ADMIN_FACTS.format(
            by=_by(db, n),
            name=rental.rentable.name,
            when=when_range(rental.starts_at, rental.ends_at, tz),
            reason=rental.cancel_reason or "",
        )
    }


MESSAGES = {rentals.CHANGED_BY_ADMIN: changed, rentals.CANCELLED_BY_ADMIN: cancelled}
