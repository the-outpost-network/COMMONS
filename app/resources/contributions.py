"""What a member logged in the ledger, for their contribution page, chat and export.

Only hand-logged entries count (not sensor entries, not entries the member
undid). A "use" counts as much as a reading: logging is the contribution, not
the amount.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.base.contributions import Section
from app.base.models import Member
from app.i18n import en
from app.resources.models import ResourceCategory, ResourceEntry

RECENT = 10
WINDOW_DAYS = 30


def counted_entries(db: Session, member: Member) -> list[ResourceEntry]:
    """The member's own hand-logged entries that still count (not undone), oldest first."""
    originals = list(
        db.scalars(
            select(ResourceEntry)
            .where(
                ResourceEntry.member_id == member.id,
                ResourceEntry.entry_type != "correction",
                ResourceEntry.channel != "sensor",
            )
            .order_by(ResourceEntry.created_at, ResourceEntry.id)
        )
    )
    if not originals:
        return []
    # The latest correction of each entry decides; a void one means it was undone.
    undone: dict[int, bool] = {}
    fixes = db.execute(
        select(ResourceEntry.corrects_id, ResourceEntry.void)
        .where(ResourceEntry.corrects_id.in_([e.id for e in originals]))
        .order_by(ResourceEntry.created_at, ResourceEntry.id)
    )
    for corrects_id, void in fixes:
        undone[corrects_id] = void
    return [e for e in originals if not undone.get(e.id, False)]


def entry_moments(db: Session, member: Member, tz: ZoneInfo, now: datetime) -> list[datetime]:
    return [e.created_at for e in counted_entries(db, member)]


def streak_moments(db: Session, member: Member, tz: ZoneInfo, now: datetime) -> list[datetime]:
    """When the longest run of days in a row first reached 1, 2, 3, … days."""
    first_of_day: dict[date, datetime] = {}
    for e in counted_entries(db, member):
        first_of_day.setdefault(e.created_at.astimezone(tz).date(), e.created_at)
    moments: list[datetime] = []
    run, previous = 0, None
    for day in sorted(first_of_day):
        run = run + 1 if previous is not None and day - previous == timedelta(days=1) else 1
        previous = day
        if run > len(moments):
            moments.append(first_of_day[day])
    return moments


COUNTERS = {"ledger_entries": entry_moments, "ledger_days_in_a_row": streak_moments}


@dataclass(frozen=True)
class CategoryShare:
    category: ResourceCategory
    mine: int  # all time
    mine_recent: int  # last WINDOW_DAYS days
    all_recent: int  # everybody's, last WINDOW_DAYS days


@dataclass(frozen=True)
class Entries:
    count: int
    shares: list[CategoryShare]
    recent: list[ResourceEntry]
    undone_ids: set[int]


def entries(db: Session, member: Member, now: datetime) -> Entries:
    counted = counted_entries(db, member)
    since = now - timedelta(days=WINDOW_DAYS)
    mine: dict[int, int] = defaultdict(int)
    mine_recent: dict[int, int] = defaultdict(int)
    for e in counted:
        mine[e.category_id] += 1
        if e.created_at >= since:
            mine_recent[e.category_id] += 1
    all_recent: dict[int, int] = (
        dict(
            db.execute(
                select(ResourceEntry.category_id, func.count())
                .where(
                    ResourceEntry.category_id.in_(list(mine)),
                    ResourceEntry.entry_type != "correction",
                    ResourceEntry.created_at >= since,
                )
                .group_by(ResourceEntry.category_id)
            ).all()
        )
        if mine
        else {}
    )
    categories = (
        db.scalars(
            select(ResourceCategory)
            .where(ResourceCategory.id.in_(list(mine)))
            .order_by(ResourceCategory.position, ResourceCategory.id)
        ).all()
        if mine
        else []
    )
    shares = [
        CategoryShare(c, mine[c.id], mine_recent[c.id], all_recent.get(c.id, 0)) for c in categories
    ]
    recent = list(
        db.scalars(
            select(ResourceEntry)
            .where(ResourceEntry.member_id == member.id, ResourceEntry.entry_type != "correction")
            .order_by(ResourceEntry.created_at.desc(), ResourceEntry.id.desc())
            .limit(RECENT)
        )
    )
    counted_ids = {e.id for e in counted}
    undone_ids = {e.id for e in recent if e.channel != "sensor" and e.id not in counted_ids}
    return Entries(len(counted), shares, recent, undone_ids)


def section(db: Session, member: Member, now: datetime) -> Section:
    data = entries(db, member, now)
    if data.count:
        parts = ", ".join(f"{sh.mine} {sh.category.name.lower()}" for sh in data.shares)
        chat = en.CHAT_ME_ENTRIES.format(count=data.count, parts=parts)
    else:
        chat = en.CHAT_ME_ENTRIES_NONE
    return Section("me_resources.html", data, chat)


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.isoformat()


def export(db: Session, member: Member) -> dict[str, list[dict[str, Any]]]:
    rows = db.scalars(
        select(ResourceEntry)
        .where(ResourceEntry.member_id == member.id)
        .order_by(ResourceEntry.created_at, ResourceEntry.id)
    )
    return {
        "resource_entries": [
            {
                "id": e.id,
                "resource": e.category.slug,
                "entry_type": e.entry_type,
                "amount": e.amount,
                "unit": e.category.unit,
                "note": e.note,
                "occurred_at": _iso(e.occurred_at),
                "created_at": _iso(e.created_at),
                "edited_at": _iso(e.edited_at),
                "channel": e.channel,
                "corrects_id": e.corrects_id,
                "void": e.void,
            }
            for e in rows
        ]
    }
