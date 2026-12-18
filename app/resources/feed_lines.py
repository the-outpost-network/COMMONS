"""How Resources reads in the COMMONS room: ledger lines, low-level alerts, the topic.

Low-level alerts (D7): after a ledger write, each category it touched is checked
against its `shortage_threshold`. Dropping below it queues one `ledger.level_low`
room line; nothing more until the level is back at or above the threshold
(`ledger.level_ok`). The newest of those lines is the alert state, so it survives
restarts and is never kept anywhere else.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base.events import Event
from app.base.textfmt import number
from app.i18n import en
from app.notifications.feed import RoomLine, who
from app.notifications.models import Notification
from app.resources import ledger
from app.resources.models import ResourceCategory, ResourceEntry

LEVEL_LOW = "ledger.level_low"
LEVEL_OK = "ledger.level_ok"
LEDGER_KINDS = ("ledger.entry_added", "ledger.entry_edited", "ledger.entry_corrected")


def _level_text(lv: ledger.Level) -> str:
    c = lv.category
    if c.kind == "flow":
        return en.FEED_TOPIC_FLOW.format(
            name=c.name, used=number(lv.used_recently or 0), unit=c.unit
        )
    if lv.value is None:
        return en.FEED_TOPIC_NONE.format(name=c.name)
    text = en.FEED_TOPIC_ITEM.format(name=c.name, value=number(lv.value), unit=c.unit)
    if lv.from_zero:
        text += " " + en.FEED_TOPIC_FROM_ZERO
    if lv.below_threshold:
        text += " " + en.FEED_TOPIC_LOW
    return text


def topic(db: Session) -> str:
    """ "COMMONS levels: Water 1,850 l · Firewood 1 m³ (from 0, low)"."""
    items = [_level_text(lv) for lv in ledger.levels(db)]
    return en.FEED_TOPIC.format(levels=" · ".join(items) if items else en.FEED_TOPIC_EMPTY)


def _amount(value: float, unit: str) -> str:
    return f"{number(value)} {unit}"


def entry_line(db: Session, entry: ResourceEntry) -> str:
    """An original entry as it counts now: "Nora: Firewood used 1.5 m³ (#42, corrected …)"."""
    c = entry.category
    base = en.FEED_ENTRY.format(
        who=who(entry.member),
        name=c.name,
        what=en.LEDGER_TYPE_PAST[entry.entry_type],
        amount=_amount(entry.amount, c.unit),
        ref=entry.id,
    )
    fix = ledger.latest_correction(db, entry)
    if fix is not None and fix.void:
        return base + " " + en.FEED_LINE_UNDONE
    if fix is not None:
        return base + " " + en.FEED_LINE_CORRECTED.format(amount=_amount(fix.amount, c.unit))
    if entry.edited_at is not None:
        return base + " " + en.FEED_LINE_EDITED
    return base


def _before(db: Session, original: ResourceEntry, correction: ResourceEntry) -> float | None:
    """What `original` counted for just before `correction` (None: it was undone)."""
    earlier = db.scalars(
        select(ResourceEntry)
        .where(ResourceEntry.corrects_id == original.id, ResourceEntry.id != correction.id)
        .where(ResourceEntry.created_at <= correction.created_at)
        .order_by(ResourceEntry.created_at.desc(), ResourceEntry.id.desc())
        .limit(1)
    ).first()
    if earlier is None:
        return original.amount
    return None if earlier.void else earlier.amount


def _ledger_item(db: Session, e: Event) -> dict[str, Any] | None:
    row = db.get(ResourceEntry, e.data["entry_id"])
    if row is None:
        return None
    original = row.corrects or row
    c = original.category
    actor = row.member
    ref = {
        "who": who(actor),
        "ref": original.id,
        "name": c.name,
        "what": en.LEDGER_TYPE_PAST[original.entry_type],
        "author": who(original.member),
    }
    if e.kind == "ledger.entry_added":
        summary = entry_line(db, original)
    elif e.kind == "ledger.entry_edited":
        summary = en.FEED_EDITED.format(
            **ref,
            before=_amount(e.data.get("old_amount", original.amount), c.unit),
            after=_amount(original.amount, c.unit),
        )
    else:
        return {"facts": correction_text(db, row), "entry_id": original.id, "topic": topic(db)}
    if e.kind != "ledger.entry_added":
        summary = f"{summary}\n{en.FEED_ENTRY_NOW.format(line=entry_line(db, original))}"
    return {"facts": summary, "entry_id": original.id, "topic": topic(db)}


def correction_text(db: Session, row: ResourceEntry) -> str:
    """A correction or undo: who changed which entry, from what to what, and how the
    entry reads now."""
    original = row.corrects or row
    c = original.category
    ref = {
        "who": who(row.member),
        "ref": original.id,
        "name": c.name,
        "what": en.LEDGER_TYPE_PAST[original.entry_type],
        "author": who(original.member),
    }
    if row.void:
        summary = en.FEED_UNDONE.format(**ref, amount=_amount(original.amount, c.unit))
    else:
        before = _before(db, original, row)
        summary = en.FEED_CORRECTED.format(
            **ref,
            before=en.FEED_VALUE_UNDONE if before is None else _amount(before, c.unit),
            after=_amount(row.amount, c.unit),
        )
    return f"{summary}\n{en.FEED_ENTRY_NOW.format(line=entry_line(db, original))}"


def alert_state(db: Session, category_id: int) -> str | None:
    """LEVEL_LOW or LEVEL_OK from the newest alert of the category (None: never)."""
    return db.scalar(
        select(Notification.kind)
        .where(Notification.kind.in_((LEVEL_LOW, LEVEL_OK)))
        .where(
            Notification.subject_kind == "resource_category",
            Notification.subject_id == category_id,
        )
        .order_by(Notification.id.desc())
        .limit(1)
    )


def _alert_item(db: Session, category_id: int) -> tuple[str, dict[str, Any]] | None:
    # Lock the category so two writes committing at once can't both alert.
    db.execute(
        select(ResourceCategory.id).where(ResourceCategory.id == category_id).with_for_update()
    )
    c = db.get(ResourceCategory, category_id)
    if c is None or not c.is_active or c.kind != "stock" or c.shortage_threshold is None:
        return None
    lv = ledger.level(db, c)
    if lv.value is None:
        return None
    was_low = alert_state(db, c.id) == LEVEL_LOW
    if lv.below_threshold == was_low:
        return None
    args = {
        "name": c.name,
        "value": _amount(lv.value, c.unit),
        "threshold": _amount(c.shortage_threshold, c.unit),
    }
    kind, text = (LEVEL_LOW, en.FEED_LOW) if lv.below_threshold else (LEVEL_OK, en.FEED_OK)
    return kind, {
        "facts": text.format(**args),
        "category_id": c.id,
        "topic": topic(db),
    }


def level_alerts(
    session: Session, events: list[Event]
) -> list[tuple[str, tuple[str, int], dict[str, Any]]]:
    """An alert for each category the events touched whose level crossed its threshold."""
    touched: list[int] = []
    for e in events:
        if e.kind in LEDGER_KINDS and e.data.get("category_id") not in touched:
            touched.append(e.data["category_id"])
    out = []
    for category_id in touched:
        alert = _alert_item(session, category_id)
        if alert is not None:
            kind, made = alert
            out.append((kind, ("resource_category", category_id), made))
    return out


LINES = {kind: RoomLine(("resource_entry", "entry_id"), _ledger_item) for kind in LEDGER_KINDS}
