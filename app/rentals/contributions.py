"""What a member rented, for their contribution page, chat and export.

A rental counts as honoured when it was kept as agreed: a space whose time is
over, or a vehicle or tool given back by its end (or with no end). Cancelling
or bringing something back late doesn't count; it doesn't take anything away either.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base.contributions import Section
from app.base.models import Member
from app.i18n import en
from app.rentals.models import Booking

RECENT = 10


def honoured(booking: Booking, now: datetime) -> datetime | None:
    """When the booking was kept as agreed, or None (not yet, cancelled, or back late)."""
    if booking.cancelled_at is not None:
        return None
    if booking.bookable.type == "space":
        return booking.blocks_until if booking.blocks_until <= now else None
    if booking.returned_at is None:
        return None
    if booking.ends_at is not None and booking.returned_at > booking.ends_at:
        return None
    return booking.returned_at


def honoured_moments(db: Session, member: Member, tz: ZoneInfo, now: datetime) -> list[datetime]:
    bookings = db.scalars(select(Booking).where(Booking.member_id == member.id))
    return sorted(t for b in bookings if (t := honoured(b, now)) is not None)


COUNTERS = {"bookings_honoured": honoured_moments}


@dataclass(frozen=True)
class Rentals:
    count: int  # not cancelled
    honoured: int
    recent: list[Booking]


def rentals(db: Session, member: Member, now: datetime) -> Rentals:
    bookings = list(
        db.scalars(
            select(Booking)
            .where(Booking.member_id == member.id)
            .order_by(Booking.starts_at.desc(), Booking.id.desc())
        )
    )
    kept = [b for b in bookings if b.cancelled_at is None]
    return Rentals(
        count=len(kept),
        honoured=sum(1 for b in kept if honoured(b, now) is not None),
        recent=bookings[:RECENT],
    )


def section(db: Session, member: Member, now: datetime) -> Section:
    data = rentals(db, member, now)
    if data.count:
        chat = en.CHAT_ME_BOOKINGS.format(kept=data.honoured, count=data.count)
    else:
        chat = en.CHAT_ME_BOOKINGS_NONE
    return Section("me_rentals.html", data, chat)


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.isoformat()


def export(db: Session, member: Member) -> dict[str, list[dict[str, Any]]]:
    """Who cancelled a booking is left out: it may be an admin."""
    rows = db.scalars(
        select(Booking).where(Booking.member_id == member.id).order_by(Booking.starts_at)
    )
    return {
        "bookings": [
            {
                "id": b.id,
                "thing": b.bookable.name,
                "starts_at": _iso(b.starts_at),
                "ends_at": _iso(b.ends_at),
                "returned_at": _iso(b.returned_at),
                "cancelled_at": _iso(b.cancelled_at),
                "note": b.note,
                "destination": b.destination,
                "channel": b.channel,
                "created_at": _iso(b.created_at),
            }
            for b in rows
        ]
    }
