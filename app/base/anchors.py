"""Chain heads in the community room, and a daily seal over the ledger.

**Anchors.** After every closed vote, and once a day, COMMONS posts the decision
log's latest entry number and fingerprint (`seq:entry_hash`) in the community room.
Members' phones then hold copies the box can't take back: if anyone later rewrote
or cut the log, `scripts/verify_log.py --anchor seq:hash` with a posted fingerprint
would fail. Each post is itself a signed `log.anchored` entry, written in the same
transaction as the room line (`app/notifications/feed.py`), so the log says which fingerprints
went out. Without a community room nothing is posted: an anchor nobody can see
witnesses nothing.

**Daily seals.** Once a day, features seal their records of the day before in
a signed entry (Resources: the ledger digest, `app/resources/ledger_digest.py`).
Missed days (the box was off) are caught up, oldest first.

The daily work runs when the community's quiet hours end (`bookings.quiet_hours_end`
while Rentals is installed, otherwise 08:00), so the room line never arrives at night.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.base import community, decision_log, features
from app.base.community_room import ROOM_KEY
from app.base.events import Event, publish
from app.base.models import DecisionLog, utcnow

log = logging.getLogger("commons.anchors")

ANCHORED = "log.anchored"
CHECK_SECONDS = 60
DAY_STARTS_AT = time(8, 0)
MAX_CATCH_UP_DAYS = 400


def room_set(db: Session) -> bool:
    return bool(community.get(db, ROOM_KEY))


def head(db: Session) -> DecisionLog | None:
    return db.scalar(select(DecisionLog).order_by(DecisionLog.seq.desc()).limit(1))


def anchor(
    db: Session, signer: decision_log.Signer, reason: str, **extra: Any
) -> DecisionLog | None:
    """Post the current head to the community room (caller commits); None without a room.

    `reason`: "proposal.closed", "daily" or "manual". The anchored entry is the one
    before this `log.anchored` entry: an entry can't contain its own hash.
    """
    if not room_set(db):
        return None
    latest = head(db)
    if latest is None:
        return None
    payload = {
        "anchored_seq": latest.seq,
        "anchored_hash": latest.entry_hash,
        "reason": reason,
        "posted_to": "community_room",
        **extra,
    }
    entry = decision_log.append(db, signer, ANCHORED, payload)
    publish(db, Event(ANCHORED, {"seq": latest.seq, "hash": latest.entry_hash}))
    return entry


@dataclass(frozen=True)
class DailySeal:
    """A signed entry a feature writes once for every day, e.g. over its records."""

    kind: str
    payload: Callable[[Session, date, ZoneInfo], dict[str, Any]]
    # The first day to seal when there is no seal yet (None: nothing to seal).
    first_day: Callable[[Session, ZoneInfo], date | None]


def day_bounds(day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(0), tz)
    return start.astimezone(UTC), datetime.combine(day + timedelta(days=1), time(0), tz).astimezone(
        UTC
    )


def _daily_anchor_done(db: Session, day: date) -> bool:
    return (
        db.scalar(
            select(DecisionLog.seq)
            .where(
                DecisionLog.kind == ANCHORED,
                DecisionLog.payload_json["reason"].astext == "daily",
                DecisionLog.payload_json["day"].astext == day.isoformat(),
            )
            .limit(1)
        )
        is not None
    )


def _starts_at(db: Session) -> time:
    """When the community's quiet hours end: a feature's setting, else 08:00."""
    for quiet_hours_end in features.all_parts("quiet_hours_end"):
        hh, mm = quiet_hours_end(db).split(":")
        return time(int(hh), int(mm))
    return DAY_STARTS_AT


def _last_sealed_day(db: Session, kind: str) -> date | None:
    row = db.scalar(
        select(DecisionLog).where(DecisionLog.kind == kind).order_by(DecisionLog.seq.desc())
    )
    return None if row is None else date.fromisoformat(row.payload_json["day"])


def run_daily(
    db: Session, signer: decision_log.Signer, tz: ZoneInfo, now: datetime | None = None
) -> dict[str, int]:
    """Today's digests and anchor, once each; caller commits. Idempotent.

    Before the quiet hours end, nothing. Then: a digest for every day from the one
    after the last digest (or the first ledger entry) up to yesterday, and one
    anchor for today if anything was logged since the last one.
    """
    now = now or utcnow()
    db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": decision_log.LOG_LOCK_ID})
    local = now.astimezone(tz)
    done = {"digests": 0, "anchors": 0}
    if local.time() < _starts_at(db):
        return done
    yesterday = local.date() - timedelta(days=1)
    # Sealed whether or not their feature is on: a gap in the seals can't be closed later.
    for seal in features.all_parts("daily_seal"):
        last = _last_sealed_day(db, seal.kind)
        day = last + timedelta(days=1) if last else seal.first_day(db, tz)
        if day is None:
            continue
        day = max(day, yesterday - timedelta(days=MAX_CATCH_UP_DAYS))
        while day <= yesterday:
            decision_log.append(db, signer, seal.kind, seal.payload(db, day, tz))
            done["digests"] += 1
            day += timedelta(days=1)
    latest = head(db)
    if (
        latest is not None
        and latest.kind != ANCHORED
        and not _daily_anchor_done(db, local.date())
        and anchor(db, signer, "daily", day=local.date().isoformat()) is not None
    ):
        done["anchors"] += 1
    return done


def _check(sm: sessionmaker[Session], signer: decision_log.Signer, tz: ZoneInfo) -> dict:
    with sm() as db, db.begin():
        return run_daily(db, signer, tz)


async def run_forever(
    sm: sessionmaker[Session],
    signer: decision_log.Signer,
    tz: ZoneInfo,
    every_seconds: float = CHECK_SECONDS,
) -> None:
    """Background loop started by the app's lifespan; one app worker, so one loop."""
    while True:
        try:
            done = await run_in_threadpool(_check, sm, signer, tz)
            if any(done.values()):
                log.info("sealed %(digests)d ledger day(s), posted %(anchors)d anchor(s)", done)
        except Exception:
            log.exception("daily ledger digest or anchor failed")
        await asyncio.sleep(every_seconds)
