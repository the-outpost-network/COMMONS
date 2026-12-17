"""What COMMONS tells people about tasks, so nobody has to chase anyone.

| When | Who is told |
|---|---|
| A task is given to someone | that person, with who gave it |
| A task is created and nobody has it | the COMMONS room, once |
| The day before it is due | the person who has it |
| The day after it was due | the person who has it |
| Two days after it was due | whoever gave it to them, or else created it |
| It is handed back | whoever gave it to them, or else created it |
| It is done | the same and the person who has it, and a quiet line in the COMMONS room |
| It is changed | the person who has it |
| It is cancelled | the person who has it, and whoever created it |
| It is taken from someone, or given to someone else | the person who had it |
| "Done" is undone | the person who has it |

Everyone a change affects hears of it, but nobody of what they did themselves
(`tasks._tell`). The changes queue
their messages in `app.tasks.tasks`; the reminders are queued by a background
check, once for each due date, so a restart sends nothing twice. Each message is
read again when it goes out: a task finished, cancelled, handed on or moved in the
meantime drops its reminders. After the reminders above, COMMONS says nothing more.
The person answers in the same chat: "done", "I can't" (hand it back).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.base import features, members
from app.base.events import Event
from app.base.models import User, utcnow
from app.i18n import en
from app.notifications import outbox
from app.notifications.feed import RoomLine
from app.notifications.models import Notification
from app.notifications.outbox import DROP
from app.tasks import tasks
from app.tasks.chat import describe
from app.tasks.models import Task

log = logging.getLogger("commons.tasks.messages")

DUE_TOMORROW = "task.due_tomorrow"
OVERDUE = "task.overdue"
OVERDUE_TO_GIVER = "task.overdue_to_giver"
# Days after the due date: the person who has it, then whoever gave it.
OVERDUE_DAYS = {OVERDUE: 1, OVERDUE_TO_GIVER: 2}


def _name(db: Session, user_id: int | None) -> str:
    if user_id is None:
        return en.TASK_FROM_COMMONS
    return members.member_name(db.get(User, user_id))


def _description(task: Task) -> str:
    return en.TASK_MESSAGE_DESCRIPTION.format(text=task.description) if task.description else ""


def _going(db: Session, n: Notification) -> Task | None:
    task = db.get(Task, n.subject_id)
    if task is None or task.is_done or task.is_cancelled:
        return None
    return task


# --- after a change ------------------------------------------------------------------


def yours(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    task = _going(db, n)
    if task is None or task.assigned_to != n.user_id:
        return DROP
    return {
        "facts": en.TASK_YOURS_FACTS.format(
            by=_name(db, n.details.get("by")), task=describe(task), more=_description(task)
        )
    }


def _now_with(db: Session, task: Task) -> str:
    if task.assigned_to is None:
        return en.TASK_NOW_OPEN
    return en.TASK_NOW_WITH.format(who=_name(db, task.assigned_to))


def handed_back(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    task = _going(db, n)
    if task is None:
        return DROP
    by, had = n.details.get("by"), n.details.get("had")
    return {
        "facts": en.TASK_HANDED_BACK_FACTS.format(
            by=_name(db, by),
            task=describe(task),
            had=en.TASK_HAD_IT.format(who=_name(db, had)) if had and had != by else "",
            now=_now_with(db, task),
        )
    }


def finished(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    task = db.get(Task, n.subject_id)
    if task is None or not task.is_done:
        return DROP
    return {
        "facts": en.TASK_FINISHED_FACTS.format(
            by=_name(db, task.done_by), task=describe(task), creator=_name(db, task.created_by)
        )
    }


def _as_it_was(before: dict) -> str:
    """The task as it was, in the words `describe` uses."""
    was = Task(title=before.get("title") or "", size=before.get("size"))
    was.due_on = date.fromisoformat(before["due_on"]) if before.get("due_on") else None
    text = describe(was).split(" ", 1)[1]  # without a number: it is the same task
    if before.get("description"):
        text += en.TASK_MESSAGE_DESCRIPTION.format(text=before["description"])
    return text


def changed(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    task = _going(db, n)
    if task is None or task.assigned_to != n.user_id:
        return DROP
    return {
        "facts": en.TASK_CHANGED_FACTS.format(
            by=_name(db, n.details.get("by")),
            before=_as_it_was(n.details.get("before") or {}),
            task=describe(task),
            more=_description(task),
        )
    }


def cancelled(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    task = db.get(Task, n.subject_id)
    if task is None or not task.is_cancelled:
        return DROP
    by = _name(db, n.details.get("by"))
    return {"facts": en.TASK_CANCELLED_FACTS.format(by=by, task=describe(task))}


def taken_away(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    task = _going(db, n)
    if task is None or task.assigned_to == n.user_id:
        return DROP
    return {
        "facts": en.TASK_TAKEN_AWAY_FACTS.format(
            by=_name(db, n.details.get("by")), task=describe(task), now=_now_with(db, task)
        )
    }


def reopened(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    task = _going(db, n)
    if task is None or task.assigned_to != n.user_id:
        return DROP
    by = _name(db, n.details.get("by"))
    return {"facts": en.TASK_REOPENED_FACTS.format(by=by, task=describe(task))}


# --- reminders -----------------------------------------------------------------------


def _reminder_task(db: Session, n: Notification) -> Task | None:
    """The task, if the reminder is still news: same due date, same person has it."""
    task = _going(db, n)
    if task is None or task.due_on is None:
        return None
    if task.due_on.isoformat() != n.details.get("due_on"):
        return None
    if task.assigned_to != n.details.get("holder"):
        return None
    return task


def due_tomorrow(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    task = _reminder_task(db, n)
    if task is None:
        return DROP
    return {
        "facts": en.TASK_DUE_TOMORROW_FACTS.format(
            task=describe(task), by=_name(db, tasks.giver(task)), more=_description(task)
        )
    }


def overdue(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    task = _reminder_task(db, n)
    if task is None:
        return DROP
    return {
        "facts": en.TASK_OVERDUE_FACTS.format(task=describe(task), by=_name(db, tasks.giver(task)))
    }


def overdue_to_giver(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    task = _reminder_task(db, n)
    if task is None:
        return DROP
    return {
        "facts": en.TASK_OVERDUE_TO_GIVER_FACTS.format(
            task=describe(task), who=_name(db, task.assigned_to)
        )
    }


def _queued(db: Session, kind: str, user_id: int, task: Task) -> bool:
    """Whether this reminder was queued for this person and this due date already."""
    return (
        db.scalar(
            select(Notification.id)
            .where(
                Notification.kind == kind,
                Notification.user_id == user_id,
                Notification.subject_kind == "task",
                Notification.subject_id == task.id,
                Notification.details["due_on"].astext == task.due_on.isoformat(),
            )
            .limit(1)
        )
        is not None
    )


def _reminders(task: Task, today: date) -> list[tuple[str, int | None]]:
    """The reminders due today for an assigned task: (kind, who)."""
    if task.due_on == today + timedelta(days=1):
        return [(DUE_TOMORROW, task.assigned_to)]
    if task.due_on == today - timedelta(days=OVERDUE_DAYS[OVERDUE]):
        return [(OVERDUE, task.assigned_to)]
    if task.due_on == today - timedelta(days=OVERDUE_DAYS[OVERDUE_TO_GIVER]):
        giver = tasks.giver(task)
        return [(OVERDUE_TO_GIVER, giver)] if giver != task.assigned_to else []
    return []


def queue_due(db: Session, now: datetime | None = None) -> int:
    """Queue every reminder that is due and not queued yet; returns how many. Commits."""
    now = now or utcnow()
    today = tasks.today(db, now)
    queued = 0
    for task in tasks.open_and_assigned(db):
        if not task.is_assigned or task.due_on is None:
            continue
        for kind, user_id in _reminders(task, today):
            if user_id is None or _queued(db, kind, user_id, task):
                continue
            details = {"due_on": task.due_on.isoformat(), "holder": task.assigned_to}
            outbox.queue(
                db, kind, user=user_id, subject=("task", task.id), details=details, now=now
            )
            queued += 1
    db.commit()
    return queued


def _check(sm: sessionmaker[Session]) -> int:
    with sm() as db:
        return queue_due(db)


async def run_forever(sm: sessionmaker[Session], every_seconds: float) -> None:
    """Background loop started by the app's lifespan; one app worker, so one loop."""
    while True:
        if await run_in_threadpool(features.is_on_now, sm, "tasks"):
            try:
                queued = await run_in_threadpool(_check, sm)
                if queued:
                    log.info("queued %d task reminder(s)", queued)
            except Exception:
                log.exception("task reminders failed")
        await asyncio.sleep(every_seconds)


MESSAGES = {
    tasks.YOURS: yours,
    tasks.HANDED_BACK: handed_back,
    tasks.FINISHED: finished,
    tasks.CHANGED: changed,
    tasks.CANCELLED: cancelled,
    tasks.TAKEN_AWAY: taken_away,
    tasks.REOPENED: reopened,
    DUE_TOMORROW: due_tomorrow,
    OVERDUE: overdue,
    OVERDUE_TO_GIVER: overdue_to_giver,
}


# --- the COMMONS room ----------------------------------------------------------------


def _open_line(db: Session, e: Event) -> dict[str, Any] | None:
    """A new task nobody has: once, when it is created, so someone can take it."""
    task = db.get(Task, e.data["task_id"])
    if task is None or not task.is_open:
        return None
    return {
        "facts": en.FEED_TASK_OPEN.format(
            task=describe(task), more=_description(task), who=_name(db, task.created_by)
        )
    }


def _done_line(db: Session, e: Event) -> dict[str, Any] | None:
    task = db.get(Task, e.data["task_id"])
    if task is None or not task.is_done:
        return None
    return {"facts": en.FEED_TASK_DONE.format(who=_name(db, task.done_by), task=describe(task))}


LINES = {
    "task.created": RoomLine(("task", "task_id"), _open_line),
    "task.done": RoomLine(("task", "task_id"), _done_line),
}
