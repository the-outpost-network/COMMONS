"""The message at the end of a rental: "Your rental of the van has ended."

A rental ends at its end time, and nobody has to tell COMMONS that the thing is
back. So that the member knows it is no longer theirs, they get one private
message at that time (not for one of the spaces that were rented once). Not when
they gave it back early or it was cancelled: then they ended it themselves.

The message is a `rental_end` row in the chat outbox (`app.notifications.outbox`),
written by a background check in the same transaction that finds the end, once
per rental (a unique index). The bot fetches it like the vote messages and
confirms delivery, so a restart loses none. It waits during the community's quiet
hours. A rental that ended longer than `CATCH_UP` ago, while the box was off, gets
no message: by then it is no longer news.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.base import features
from app.base.models import utcnow
from app.i18n import en
from app.notifications.models import ChatNotification
from app.notifications.outbox import render
from app.rentals import rentables
from app.rentals.models import Rentable, Rental

log = logging.getLogger("commons.rentals.end_messages")

KIND = "rental_end"
CATCH_UP = timedelta(hours=6)


def _hhmm(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))


def is_quiet(now: datetime, settings: rentables.RentalSettings, tz: ZoneInfo) -> bool:
    """Whether `now` is in the community's quiet hours (e.g. 22:00 to 08:00)."""
    t = now.astimezone(tz).time()
    start, end = _hhmm(settings.quiet_hours_start), _hhmm(settings.quiet_hours_end)
    if start == end:
        return False
    if start < end:
        return start <= t < end
    return t >= start or t < end


def ended(db: Session, now: datetime) -> list[Rental]:
    """Vehicle and tool rentals that ended at their end time since `now - CATCH_UP`."""
    q = (
        select(Rental)
        .join(Rentable)
        .where(
            Rentable.type != "space",
            Rental.cancelled_at.is_(None),
            Rental.returned_at.is_(None),
            Rental.blocks_until <= now,
            Rental.blocks_until > now - CATCH_UP,
        )
        .order_by(Rental.blocks_until, Rental.id)
    )
    return list(db.scalars(q))


def queue_due(db: Session, now: datetime | None = None) -> int:
    """Write the end message of each rental that has ended; returns how many are new. Commits."""
    now = now or utcnow()
    queued = 0
    for rental in ended(db, now):
        added = db.execute(
            insert(ChatNotification)
            .values(rental_id=rental.id, kind=KIND, created_at=now)
            .on_conflict_do_nothing(
                index_elements=["rental_id"], index_where=text("kind = 'rental_end'")
            )
            .returning(ChatNotification.id)
        )
        queued += added.first() is not None
    db.commit()
    return queued


def pending(
    db: Session, rows: list[ChatNotification], *, now: datetime, tz: ZoneInfo
) -> dict[int, dict[str, Any]]:
    """The end messages among the outbox's waiting rows that may go out now."""
    ours = [n for n in rows if n.kind == KIND]
    if not ours or is_quiet(now, rentables.settings(db), tz):
        return {}
    out: dict[int, dict[str, Any]] = {}
    for n in ours:
        rental = db.get(Rental, n.rental_id)
        if rental is None or rental.cancelled_at is not None:
            continue
        member = rental.member
        if not member.is_active or not member.matrix_user_id:
            continue
        message, html = render(
            [[en.RENTAL_ENDED_MESSAGE.format(lower=rental.rentable.name.lower())]]
        )
        out[n.id] = {
            "id": n.id,
            "text": message,
            "html": html,
            "recipients": [member.matrix_user_id],
            "proposal_id": None,
            "keys": [],
        }
    return out


def _check(sm: sessionmaker[Session]) -> int:
    with sm() as db:
        return queue_due(db)


async def run_forever(sm: sessionmaker[Session], every_seconds: float) -> None:
    """Background loop started by the app's lifespan; one app worker, so one loop."""
    while True:
        if await run_in_threadpool(features.is_on_now, sm, "rentals"):
            try:
                queued = await run_in_threadpool(_check, sm)
                if queued:
                    log.info("queued %d end-of-rental message(s)", queued)
            except Exception:
                log.exception("end-of-rental messages failed")
        await asyncio.sleep(every_seconds)
