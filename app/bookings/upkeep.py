"""What bookings add to a member's data export, and the daily removal of old names."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.base.models import User
from app.bookings import bookings, checklists
from app.bookings.models import Booking

log = logging.getLogger("commons.bookings")
DAY_SECONDS = 24 * 60 * 60


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.astimezone(UTC).isoformat()


def _where(place) -> str:
    sleeps_in = place.bed or place.tent or place.van
    space = place.space_of
    if sleeps_in is None:
        return space.name if space else ""
    return f"{sleeps_in.name}, {space.name}" if space else sleeps_in.name


def export(db: Session, member: User) -> dict[str, list[dict[str, Any]]]:
    """The member's own bookings and what they ticked off on the checklists. Who
    confirmed, declined or cancelled is left out."""
    rows = db.scalars(
        select(Booking).where(Booking.user_id == member.id).order_by(Booking.arrives_on)
    )
    return {
        "bookings": [
            {
                "id": b.id,
                "arrives_on": b.arrives_on.isoformat(),
                "leaves_on": b.leaves_on.isoformat(),
                "places": [{"where": _where(p), "people": p.people} for p in b.places],
                "note": b.note,
                "confirmed_at": _iso(b.confirmed_at),
                "declined_at": _iso(b.declined_at),
                "decline_reason": b.decline_reason,
                "cancelled_at": _iso(b.cancelled_at),
                "arrived_at": _iso(b.arrived_at),
                "left_at": _iso(b.left_at),
                "someone_stays_on": b.someone_stays_on,
                "created_at": _iso(b.created_at),
            }
            for b in rows
        ],
        "checklist_ticks": checklists.export(db, member),
    }


def _remove_old_names(sm: sessionmaker[Session]) -> int:
    with sm() as db:
        removed = bookings.remove_old_names(db)
        db.commit()
        return removed


async def run_forever(sm: sessionmaker[Session], every_seconds: float = DAY_SECONDS) -> None:
    """Background loop started by the app's lifespan: once at the start, then daily.

    Runs also while Bookings is switched off: names are removed on time either way.
    """
    while True:
        try:
            removed = await run_in_threadpool(_remove_old_names, sm)
            if removed:
                log.info("removed the names of %d old booking(s)", removed)
        except Exception:
            log.exception("removing old booking names failed")
        await asyncio.sleep(every_seconds)
