"""Undo and corrections from chat: "undo", "that was wrong, it was 1.5", "#42 should be 2".

The model fills in the `correct_entry` tool: which entry (its number, or the member's
own last one) and what it should have been (or nothing: undo). Code then

- finds the entry: the number given, else the sender's own newest entry (of the
  resource named),
- checks the unit and the rules through `ledger.fix_entry`, which decides between
  editing (author, inside 15 minutes) and a correction row (later, or an admin fixing
  someone else's entry); an undo is always a void correction,
- and repeats the entry with its value before and after, so a wrong guess is seen at once.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base.models import User
from app.base.textfmt import number
from app.i18n import en
from app.resources import chat_ledger, ledger, units
from app.resources.models import ResourceEntry

# Without a number, "undo" only reaches back this far: a stray "undo" shouldn't
# quietly drop something logged last week. Older entries are fixed by number.
LAST_ENTRY_MAX_AGE = timedelta(hours=24)


@dataclass(frozen=True)
class FixRequest:
    entry_ref: int | None = None  # "#42"; None = the sender's last entry
    amount: float | None = None  # what it should have been; None = undo
    resource: str | None = None  # "the firewood was 1.5": the last firewood entry
    unit: str | None = None
    undo: bool = False  # the member asked to undo (amount must then be None)


def _who(member: User) -> str:
    return member.display_name or member.matrix_user_id.removeprefix("@").split(":", 1)[0]


def _value(amount: float | None, unit: str) -> str:
    return en.FIX_VALUE_UNDONE if amount is None else f"{number(amount)} {unit}"


def _find(db: Session, member: User, req: FixRequest, now: datetime) -> ResourceEntry | str:
    """The entry the member means, or a reply asking for more."""
    if req.entry_ref is not None:
        entry = ledger.get(db, req.entry_ref)
        if entry is None:
            return en.FIX_NOT_FOUND.format(ref=req.entry_ref)
        return entry.corrects or entry
    category = None
    if req.resource:
        category = chat_ledger.resolve(db, req.resource)
        if category is None:
            return en.FIX_WHICH_RESOURCE.format(resource=req.resource)
    entry = ledger.last_entry(db, member, category)
    if entry is None:
        return en.FIX_NOTHING_YET
    if now - entry.created_at > LAST_ENTRY_MAX_AGE:
        return en.FIX_LAST_TOO_OLD.format(name=entry.category.name.lower(), ref=entry.id)
    return entry


def fix(db: Session, member: User, req: FixRequest, *, now: datetime, tz: ZoneInfo) -> str:
    """Undo or correct an entry as `member` and say what changed (or ask)."""
    if req.amount is None and not req.undo:
        return en.FIX_NEED_AMOUNT
    found = _find(db, member, req, now)
    if isinstance(found, str):
        return found
    entry = found
    category = entry.category
    if req.unit and not units.same(req.unit, category.unit):
        return en.LOG_WRONG_UNIT.format(name=category.name, unit=category.unit, given=req.unit)
    try:
        done = ledger.fix_entry(db, member, entry, req.amount, channel="matrix", now=now)
    except ledger.NotAllowed:
        db.rollback()
        return en.FIX_NOT_YOURS.format(ref=entry.id)
    except ledger.LedgerError as e:
        db.rollback()
        return en.FIX_REFUSED.format(reason=str(e))
    db.commit()
    what = en.FIX_WHAT.format(
        ref=entry.id,
        name=category.name,
        what=en.LEDGER_TYPE_PAST[entry.entry_type],
        who=_who(entry.member),
        when=chat_ledger.when_text(entry.occurred_at, now, tz),
    )
    if done.mode == "undone":
        reply = en.FIX_UNDONE.format(entry=what, before=_value(done.before, category.unit))
    else:
        reply = (en.FIX_EDITED if done.mode == "edited" else en.FIX_CORRECTED).format(
            entry=what,
            before=_value(done.before, category.unit),
            after=_value(done.after, category.unit),
        )
    level = chat_ledger.level_text(db, category, now)
    return f"{reply} {level}" if level else reply
