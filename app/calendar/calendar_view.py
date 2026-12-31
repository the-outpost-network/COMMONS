"""What the calendar page shows: days, the rentals on each day, and what other
features add to a day (their `calendar` part, e.g. who stays on the property).

Pure reading; the page (app/calendar/calendar_page.py) renders it. All days are days in
the community's time zone, so a rental from 23:00 to 01:00 shows on both days,
and the daylight-saving switches don't shift anything.

A rental shows from its start until its end, or until it was given back early;
cancelled rentals don't show. There are no private rentals: everyone sees the
thing, the member, the note and, for vehicles, where to.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import features
from app.base.features import CalendarSource, DayLine
from app.base.models import User, utcnow
from app.i18n import en
from app.rentals import rentables
from app.rentals import rentals as cal
from app.rentals.models import THING_TYPES, Rentable, Rental

VIEWS = ("month", "week")
PER_DAY = 3  # month view: more than this become "+n more" (two-line chips)


@dataclass
class Item:
    """One rental on one day."""

    rental: Rental
    starts_today: bool
    ends_today: bool
    start: datetime  # local
    end: datetime  # local: the end, or when it was given back early


@dataclass(frozen=True)
class Line:
    """What another feature has on one day; `kind` is its key, for the colour."""

    kind: str
    line: DayLine


@dataclass
class Day:
    day: date
    in_month: bool
    is_today: bool
    items: list[Item] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)

    @property
    def shown(self) -> list[Item]:
        return self.items[:PER_DAY]

    @property
    def more(self) -> int:
        return max(0, len(self.items) - PER_DAY)


@dataclass
class Filter:
    """What to show: everything, one type of rental, one thing, or what one other
    feature adds (`source`, e.g. the stays)."""

    type: str | None = None
    thing: Rentable | None = None
    source: str | None = None

    def query(self) -> dict[str, str]:
        if self.thing is not None:
            return {"thing": self.thing.slug}
        if self.type is not None:
            return {"type": self.type}
        if self.source is not None:
            return {"type": self.source}
        return {}

    @property
    def rentals(self) -> bool:
        return self.source is None

    def shows(self, source: CalendarSource) -> bool:
        return self.query() == {} or self.source == source.key


def sources(db: Session) -> list[CalendarSource]:
    return features.parts(db, "calendar")


def make_filter(db: Session, type_: str | None, thing: str | None) -> Filter:
    """Unknown values are ignored, not errors: an old bookmark still opens the calendar."""
    if thing:
        found = rentables.by_slug(db, thing)
        if found is not None:
            return Filter(thing=found)
    if type_ in THING_TYPES:
        return Filter(type=type_)
    if any(s.key == type_ for s in sources(db)):
        return Filter(source=type_)
    return Filter()


def nothing(flt: Filter, sources_: list[CalendarSource]) -> str:
    """What an empty day says, for what is shown."""
    if flt.query() == {}:
        return en.CAL_NOTHING
    return next((s.nothing for s in sources_ if s.key == flt.source), en.CAL_NOTHING_RENTED)


def local_range(first: date, last: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """[first 00:00, last+1 00:00) in local time, as UTC."""
    return cal.day_range(first, last, tz)


def rentals_between(db: Session, start: datetime, end: datetime, flt: Filter) -> list[Rental]:
    """Rentals that show somewhere in [start, end): not cancelled, overlapping."""
    q = (
        select(Rental)
        .join(Rental.rentable)
        .where(
            Rental.cancelled_at.is_(None),
            Rental.starts_at < end,
            Rental.blocks_until > start,
        )
    )
    if flt.thing is not None:
        q = q.where(Rental.rentable_id == flt.thing.id)
    elif flt.type is not None:
        q = q.where(Rentable.type == flt.type)
    return list(db.scalars(q.order_by(Rental.starts_at, Rental.id)).unique())


def days(first: date, last: date, month: int | None, today: date) -> list[Day]:
    out, d = [], first
    while d <= last:
        out.append(Day(d, month is None or d.month == month, d == today))
        d += timedelta(days=1)
    return out


def place(days_: list[Day], found: list[Rental], tz: ZoneInfo) -> None:
    """Put each rental on every day it touches."""
    by_day = {d.day: d for d in days_}
    for b in found:
        start = b.starts_at.astimezone(tz)
        end = b.blocks_until.astimezone(tz)
        last = (end - timedelta(microseconds=1)).date() if end > start else start.date()
        d = start.date()
        while d <= last:
            if d in by_day:
                by_day[d].items.append(
                    Item(
                        rental=b,
                        starts_today=d == start.date(),
                        ends_today=d == last,
                        start=start,
                        end=end,
                    )
                )
            d += timedelta(days=1)


@dataclass
class View:
    kind: str  # month | week
    anchor: date
    first: date
    last: date
    weeks: list[list[Day]]
    prev: date
    next: date
    flt: Filter
    holders: list[Rental]  # who has what right now
    had_last: Rental | None  # one thing shown and free now: who had it last

    @property
    def title_month(self) -> str:
        return f"{self.anchor:%B %Y}"


def add_lines(db: Session, days_: list[Day], member: User, flt: Filter) -> None:
    """What the other features have on these days, as `member` may see it."""
    first, last = days_[0].day, days_[-1].day
    for source in sources(db):
        if not flt.shows(source):
            continue
        found = source.days(db, member, first, last)
        for d in days_:
            if d.day in found:
                d.lines += [Line(source.key, line) for line in found[d.day]]


def build(
    db: Session,
    kind: str,
    anchor: date,
    flt: Filter,
    tz: ZoneInfo,
    *,
    member: User | None = None,
    now: datetime | None = None,
) -> View:
    """Without `member`, only the rentals: everyone may see those."""
    now = now or utcnow()
    today = now.astimezone(tz).date()
    if kind == "week":
        first = anchor - timedelta(days=anchor.weekday())
        last = first + timedelta(days=6)
        month = None
        prev, nxt = anchor - timedelta(days=7), anchor + timedelta(days=7)
    else:
        start_of_month = anchor.replace(day=1)
        next_month = (start_of_month + timedelta(days=32)).replace(day=1)
        first = start_of_month - timedelta(days=start_of_month.weekday())
        end_of_month = next_month - timedelta(days=1)
        last = end_of_month + timedelta(days=6 - end_of_month.weekday())
        month = anchor.month
        prev = (start_of_month - timedelta(days=1)).replace(day=1)
        nxt = next_month
    all_days = days(first, last, month, today)
    start, end = local_range(first, last, tz)
    if flt.rentals:
        place(all_days, rentals_between(db, start, end, flt), tz)
    if member is not None:
        add_lines(db, all_days, member, flt)
    weeks = [all_days[i : i + 7] for i in range(0, len(all_days), 7)]
    holders = [
        b
        for t in rentables.list_active(db)
        if flt.rentals
        and (flt.thing is None or t.id == flt.thing.id)
        and (flt.type in (None, t.type))
        for b in cal.who_has(db, t, now)
    ]
    had_last = None
    if flt.thing is not None and not holders:
        had_last = cal.last_holder(db, flt.thing, now)
    return View(kind, anchor, first, last, weeks, prev, nxt, flt, holders, had_last)


def parse_day(raw: str | None, today: date) -> date:
    """`2026-11-16` or today; nonsense is today, not an error."""
    if raw:
        try:
            return date.fromisoformat(raw[:10])
        except ValueError:
            pass
    return today
