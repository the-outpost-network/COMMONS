"""The message at the end of a rental: "Your rental of the van has ended."

A rental ends at its end time, and nobody has to tell COMMONS that the thing is
back. So that the member knows it is no longer theirs, they get one private
message at that time (not for one of the spaces that were rented once). Not when
they gave it back early or it was cancelled: then they ended it themselves.

The message is a `rental.ended` notification (`app.notifications.outbox`), queued
by a background check in the same transaction that finds the end, once per rental.
The bot fetches it like the vote messages and confirms delivery, so a restart loses
none. It waits during the community's quiet hours. A rental that ended longer than
`CATCH_UP` ago, while the box was off, gets no message: by then it is no longer news.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.base import features
from app.base.models import utcnow
from app.i18n import en
from app.notifications import outbox
from app.notifications.models import Notification
from app.notifications.outbox import DROP, render
from app.rentals.models import Rentable, Rental

log = logging.getLogger("commons.rentals.end_messages")

KIND = "rental.ended"
CATCH_UP = timedelta(hours=6)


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
        subject = ("rental", rental.id)
        if not outbox.exists(db, KIND, subject=subject):
            outbox.queue(db, KIND, user=rental.user_id, subject=subject, now=now)
            queued += 1
    db.commit()
    return queued


def message(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    rental = db.get(Rental, n.subject_id)
    if rental is None or rental.cancelled_at is not None:
        return DROP
    text, html = render([[en.RENTAL_ENDED_MESSAGE.format(lower=rental.rentable.name.lower())]])
    return {"text": text, "html": html}


MESSAGES = {KIND: message}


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
