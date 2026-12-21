"""Writing resource entries from chat: "we used 2 m³ of firewood".

The model fills in the `log_entry` tool: which resource, what happened, how much, which
unit, when. Code then

- finds the resource by its name, id or chat words,
- checks the unit against the resource's own unit,
- says what is missing or unclear instead of guessing,
- writes through `ledger.add_entry` as the member who wrote (never anyone else),
- and repeats what it wrote, with the new level.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base import features
from app.base.models import User
from app.base.textfmt import number
from app.i18n import en
from app.resources import categories, ledger, units
from app.resources.models import ResourceCategory


@dataclass(frozen=True)
class LogRequest:
    resource: str | None
    entry_type: str | None  # reading / use / add, or None if unclear
    amount: float | None
    unit: str | None = None
    day: str | None = None  # "today" / "yesterday"
    time: str | None = None  # "HH:MM", local time
    note: str | None = None


# --- resolving -------------------------------------------------------------------


def resolve(db: Session, words: str | None) -> ResourceCategory | None:
    """The resource the member means: the whole phrase, else exactly one of its words."""
    if not words:
        return None
    found = categories.resolve(db, words)
    if found is not None:
        return found
    hits: dict[int, ResourceCategory] = {}
    for word in re.findall(r"[\w'\u2019-]+", words):
        if (c := categories.resolve(db, word)) is not None:
            hits[c.id] = c
    return next(iter(hits.values())) if len(hits) == 1 else None


def occurred_at(req: LogRequest, now: datetime, tz: ZoneInfo) -> datetime | None:
    """When it happened, from "yesterday" / "at 08:30" (local time); None = now."""
    if req.day is None and req.time is None:
        return None
    local = now.astimezone(tz)
    if req.day == "yesterday":
        local -= timedelta(days=1)
    if req.time is not None:
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", req.time)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise ledger.LedgerError("the time isn't valid")
        local = local.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
    return local


def _names(cats: list[ResourceCategory]) -> str:
    return ", ".join(c.name for c in cats)


# --- acting -----------------------------------------------------------------------


def log(db: Session, member: User, req: LogRequest, *, now: datetime, tz: ZoneInfo) -> str:
    """Log `req` as `member` and say what happened (or ask what's missing)."""
    active = categories.list_active(db)
    if not active:
        return en.LOG_NO_RESOURCES
    category = resolve(db, req.resource)
    if category is None:
        return en.LOG_WHICH_RESOURCE.format(names=_names(active))
    allowed = ledger.TYPES_FOR_KIND[category.kind]
    if req.amount is None or isinstance(req.amount, bool):
        return en.LOG_NEED_AMOUNT.format(name=category.name, unit=category.unit)
    if req.entry_type not in allowed:
        return en.LOG_NEED_TYPE.format(
            name=category.name,
            options=" / ".join(en.LOG_TYPE_WORDS[t] for t in allowed),
        )
    if req.unit and not units.same(req.unit, category.unit):
        return en.LOG_WRONG_UNIT.format(name=category.name, unit=category.unit, given=req.unit)
    try:
        entry = ledger.add_entry(
            db,
            member,
            category,
            req.entry_type,
            req.amount,
            channel="matrix",
            note=req.note,
            occurred_at=occurred_at(req, now, tz),
            now=now,
        )
    except ledger.LedgerError as e:
        db.rollback()
        return en.LOG_REFUSED.format(reason=str(e))
    db.commit()
    reply = en.LOG_DONE.format(
        amount=number(entry.amount),
        unit=category.unit,
        name=category.name,
        what=en.LEDGER_TYPE_PAST[entry.entry_type],
        who=member.display_name or member.matrix_user_id.removeprefix("@").split(":", 1)[0],
        when=when_text(entry.occurred_at, now, tz),
    )
    level = level_text(db, category, now)
    if level:
        reply += " " + level
    reply += " " + en.LOG_UNDO_HINT
    if entry.entry_type == "add":
        for part in features.parts(db, "tasks_for_resource"):
            reply += "".join(" " + line for line in part(db, member, category.id))
    return reply


def when_text(dt: datetime, now: datetime, tz: ZoneInfo) -> str:
    """ "14:20" today, else "09.11. 14:20" (local time)."""
    when = dt.astimezone(tz)
    if when.date() == now.astimezone(tz).date():
        return when.strftime("%H:%M")
    return when.strftime("%d.%m. %H:%M")


def level_text(db: Session, category: ResourceCategory, now: datetime) -> str:
    """ "Water is now at 950 l." (+ a warning), or "" for a flow resource."""
    level = ledger.level(db, category, now)
    if level.value is not None:
        text = en.LOG_LEVEL_NOW.format(
            name=category.name, value=number(level.value), unit=category.unit
        )
        if level.from_zero:
            text += " " + en.LOG_FROM_ZERO.format(name=category.name.lower())
        return text + " " + en.LOG_RUNNING_LOW if level.below_threshold else text
    if category.kind == "stock":
        return en.LOG_NO_LEVEL_YET.format(name=category.name)
    return ""
