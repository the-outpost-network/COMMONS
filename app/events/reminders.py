"""The event messages that come with time, not with a change.

- `asks_again_days` before the start: everyone invited who hasn't answered is asked once
  more, unless they were invited, or told of a change, less than a day ago, or the event
  is full.
- `reminds_before_hours` before the start: everyone who said yes or maybe is reminded. If
  the quiet hours would hold that back until (almost) the start, it goes out the evening
  before. Whoever answered, or was told of a change, after that moment knows already.

A background check queues them, each once: the first for each event, the second for each
start, so an event that moves is reminded of again and a restart sends nothing twice.
Whether it is still news is decided when it goes out (app/events/messages.py).
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, time, timedelta

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.base import community, features, members
from app.base.models import ConfigKV, utcnow
from app.events import events
from app.events.models import NO, Event
from app.notifications import outbox
from app.notifications.models import Notification

log = logging.getLogger("commons.events")

SETTINGS_KEY = "events"
A_DAY = timedelta(days=1)
# A reminder held back by the quiet hours still has to come this long before the start...
STILL_USEFUL = timedelta(hours=1)
# ...or it goes out this long before the quiet hours begin.
BEFORE_QUIET = timedelta(hours=1)


class EventSettings(BaseModel):
    """How COMMONS reminds people of events (config key `events`)."""

    model_config = ConfigDict(extra="forbid")

    # Who hasn't answered is asked once more this many days before the start.
    asks_again_days: int = Field(default=2, ge=1, le=14)
    # Who said yes or maybe is reminded this many hours before the start.
    reminds_before_hours: int = Field(default=3, ge=1, le=48)


def settings(db: Session) -> EventSettings:
    row = db.get(ConfigKV, SETTINGS_KEY)
    return EventSettings() if row is None else EventSettings.model_validate(row.value_json)


def reminder_time(db: Session, event: Event) -> datetime:
    """When those who come are reminded."""
    wanted = event.starts_at - timedelta(hours=settings(db).reminds_before_hours)
    if outbox.send_time(db, wanted) <= event.starts_at - STILL_USEFUL:
        return wanted
    tz = community.timezone(db)
    begin = time.fromisoformat(outbox.quiet_hours(db)[0])
    local = wanted.astimezone(tz)
    evening = datetime.combine(local.date(), begin, tz)
    if evening > local:
        evening = datetime.combine(local.date() - A_DAY, begin, tz)
    return evening.astimezone(wanted.tzinfo) - BEFORE_QUIET


def _queue(db: Session, kind: str, user_id: int, event: Event, now: datetime) -> None:
    details = {"starts_at": event.starts_at.isoformat()}
    outbox.queue(db, kind, user=user_id, subject=("event", event.id), details=details, now=now)


def _ask_again(db: Session, event: Event, told: Iterable[Notification], now: datetime) -> int:
    first = event.starts_at - timedelta(days=settings(db).asks_again_days)
    if not first <= now < reminder_time(db, event) or events.is_full(event):
        return 0
    heard: dict[int, list[Notification]] = defaultdict(list)
    for n in told:
        heard[n.user_id].append(n)
    queued = 0
    for person in members.list_members(db):
        if not events.is_invited(event, person) or events.answer_of(event, person) is not None:
            continue
        theirs = heard[person.id]
        if any(n.kind == events.ASKED_AGAIN for n in theirs):
            continue
        if any(n.sent_at is None or n.sent_at > now - A_DAY for n in theirs):
            continue
        _queue(db, events.ASKED_AGAIN, person.id, event, now)
        queued += 1
    return queued


def _remind(db: Session, event: Event, told: Iterable[Notification], now: datetime) -> int:
    since = reminder_time(db, event)
    if not since <= now < event.starts_at:
        return 0
    start = event.starts_at.isoformat()
    know = {
        n.user_id
        for n in told
        if (n.kind == events.SOON and n.details.get("starts_at") == start)
        or (n.kind == events.CHANGED and n.created_at >= since)
    }
    queued = 0
    for answer in event.answers:
        if answer.answer == NO or answer.user_id in know or answer.answered_at >= since:
            continue
        _queue(db, events.SOON, answer.user_id, event, now)
        queued += 1
    return queued


def queue_due(db: Session, now: datetime | None = None) -> int:
    """Queue every reminder that is due and not queued yet; returns how many. Commits."""
    now = now or utcnow()
    ahead = [e for e in events.coming(db, now) if e.starts_at > now]
    told: dict[int, list[Notification]] = defaultdict(list)
    for n in db.scalars(
        select(Notification).where(
            Notification.subject_kind == "event",
            Notification.subject_id.in_([e.id for e in ahead]),
            Notification.user_id.is_not(None),
        )
    ):
        told[n.subject_id].append(n)
    queued = sum(
        _ask_again(db, e, told[e.id], now) + _remind(db, e, told[e.id], now) for e in ahead
    )
    db.commit()
    return queued


def check(sm: sessionmaker[Session]) -> int:
    with sm() as db:
        return queue_due(db)


async def run_forever(sm: sessionmaker[Session], every_seconds: float) -> None:
    """Background loop started by the app's lifespan; one app worker, so one loop."""
    while True:
        try:
            if await run_in_threadpool(features.is_on_now, sm, "events"):
                queued = await run_in_threadpool(check, sm)
                if queued:
                    log.info("queued %d event reminder(s)", queued)
        except Exception:
            log.exception("event reminders failed")
        await asyncio.sleep(every_seconds)
