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
from app.base.models import User
from app.i18n import en
from app.rentals.models import Rental

RECENT = 10


def honoured(rental: Rental, now: datetime) -> datetime | None:
    """When the rental was kept as agreed, or None (not yet, cancelled, or back late)."""
    if rental.cancelled_at is not None:
        return None
    if rental.rentable.type == "space":
        return rental.blocks_until if rental.blocks_until <= now else None
    if rental.returned_at is None:
        return None
    if rental.ends_at is not None and rental.returned_at > rental.ends_at:
        return None
    return rental.returned_at


def honoured_moments(db: Session, member: User, tz: ZoneInfo, now: datetime) -> list[datetime]:
    rentals = db.scalars(select(Rental).where(Rental.user_id == member.id))
    return sorted(t for b in rentals if (t := honoured(b, now)) is not None)


COUNTERS = {"rentals_honoured": honoured_moments}


@dataclass(frozen=True)
class Rentals:
    count: int  # not cancelled
    honoured: int
    recent: list[Rental]


def rentals(db: Session, member: User, now: datetime) -> Rentals:
    rentals = list(
        db.scalars(
            select(Rental)
            .where(Rental.user_id == member.id)
            .order_by(Rental.starts_at.desc(), Rental.id.desc())
        )
    )
    kept = [b for b in rentals if b.cancelled_at is None]
    return Rentals(
        count=len(kept),
        honoured=sum(1 for b in kept if honoured(b, now) is not None),
        recent=rentals[:RECENT],
    )


def section(db: Session, member: User, now: datetime) -> Section:
    data = rentals(db, member, now)
    if data.count:
        chat = en.CHAT_ME_RENTALS.format(kept=data.honoured, count=data.count)
    else:
        chat = en.CHAT_ME_RENTALS_NONE
    return Section("me_rentals.html", data, chat)


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.isoformat()


def export(db: Session, member: User) -> dict[str, list[dict[str, Any]]]:
    """Who cancelled a rental is left out: it may be an admin."""
    rows = db.scalars(select(Rental).where(Rental.user_id == member.id).order_by(Rental.starts_at))
    return {
        "rentals": [
            {
                "id": b.id,
                "thing": b.rentable.name,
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
