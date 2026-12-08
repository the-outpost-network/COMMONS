"""What a member rented, for their contribution page, chat and export.

Every rental that took place counts: it was not cancelled and its time is over
(at its end, or when it was given back early).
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


def took_place(rental: Rental, now: datetime) -> datetime | None:
    """When the rental was over, if it took place; None if cancelled or not over yet."""
    if rental.cancelled_at is not None or rental.blocks_until > now:
        return None
    return rental.blocks_until


def rented_moments(db: Session, member: User, tz: ZoneInfo, now: datetime) -> list[datetime]:
    rentals = db.scalars(select(Rental).where(Rental.user_id == member.id))
    return sorted(t for b in rentals if (t := took_place(b, now)) is not None)


# The counter keeps its name: badge rules in community files refer to it.
COUNTERS = {"rentals_honoured": rented_moments}


@dataclass(frozen=True)
class Rentals:
    count: int  # took place
    recent: list[Rental]


def rentals(db: Session, member: User, now: datetime) -> Rentals:
    rentals = list(
        db.scalars(
            select(Rental)
            .where(Rental.user_id == member.id)
            .order_by(Rental.starts_at.desc(), Rental.id.desc())
        )
    )
    return Rentals(
        count=sum(1 for b in rentals if took_place(b, now) is not None),
        recent=rentals[:RECENT],
    )


def section(db: Session, member: User, now: datetime) -> Section:
    data = rentals(db, member, now)
    chat = en.CHAT_ME_RENTALS.format(count=data.count) if data.count else en.CHAT_ME_RENTALS_NONE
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
