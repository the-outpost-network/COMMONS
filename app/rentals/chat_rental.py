"""Rentals from chat: what the rental tools do (app/rentals/chat.py).

Everything the web calendar can do with a member's own rentals works here too, for
vehicles and tools alike: rent a thing now or later, until an end or for the
community's rental length, with a note and, for a vehicle, where to; ask who has a thing
or had it last; give a thing back early, change until when one has it, cancel a rental.

The model names the thing and gives the times. Code then

- finds the thing by its name, spelling variants included, and asks when none or
  several match,
- acts as the sender through `app.rentals.rentals` (`channel="matrix"`), with the same
  checks as the web; someone else's rental is out of reach,
- and on a conflict says who has the thing and when it is free next.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import community, days, members
from app.base.models import User
from app.base.textfmt import when_range
from app.i18n import en
from app.rentals import rentables
from app.rentals import rentals as cal
from app.rentals.models import Rentable, Rental

# Looking for the nearest free time gives up after this many tries.
FREE_SLOT_TRIES = 50
# "2026-12-07 14:00", as the tools ask for it.
_CLOCK = re.compile(r"\s*(\d{1,2}:\d{2})\s*")
_WHEN = re.compile(r"\s*(\S.*?)(?: at |[ T])\s*(\d{1,2}):(\d{2})\s*")


# --- finding a thing by its name -------------------------------------------------

_WORD = re.compile(r"[^\W\d_][\w'\u2019-]*")


def _norm(word: str) -> str:
    """ "Theater's" -> "theater", "theatre" -> "theater", "saws" -> "saw"."""
    w = word.casefold().replace("\u2019", "'")
    w = re.sub(r"'s?$", "", w)
    if w.endswith("tre"):
        w = w[:-3] + "ter"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    return w


def _one_edit(a: str, b: str) -> bool:
    """At most one letter added, dropped, changed or two swapped ("theatr", "workhsop")."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [k for k in range(len(a)) if a[k] != b[k]]
        if len(diff) == 1:
            return True
        x, y = diff[0], diff[-1]
        return len(diff) == 2 and y == x + 1 and a[x] == b[y] and a[y] == b[x]
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:k] + long_[k + 1 :] == short for k in range(len(long_)))


def same_word(said: str, name: str) -> bool:
    """Whether a word means a word of a thing's name.

    Spelling variants and plurals always count; one typo only in longer words, so
    "car" never matches "cart".
    """
    a, b = _norm(said), _norm(name)
    return a == b or (min(len(a), len(b)) >= 5 and _one_edit(a, b))


def _named(text: str, name: str) -> bool:
    """Whether `name` (word by word, loosely) stands in `text`."""
    words = [w.group() for w in _WORD.finditer(text)]
    want = [w.group() for w in _WORD.finditer(name)]
    return bool(want) and any(
        all(same_word(words[k + n], want[n]) for n in range(len(want)))
        for k in range(len(words) - len(want) + 1)
    )


def find_things(db: Session, words: str) -> list[Rentable]:
    """The things `words` names, longest name first; an active one over an archived
    namesake."""
    found: list[Rentable] = []
    names: set[str] = set()
    for thing in sorted(rentables.list_all(db), key=lambda t: (-len(t.name), not t.is_active)):
        if thing.name.casefold() in names or not _named(words, thing.name):
            continue
        names.add(thing.name.casefold())
        found.append(thing)
    return found


def thing_named(db: Session, words: str) -> Rentable | str:
    """The one thing `words` names, or what to tell the model instead."""
    found = find_things(db, words)
    if len(found) == 1:
        return found[0]
    if found:
        return en.CHAT_RENT_WHICH.format(names=" or ".join(t.name for t in found))
    things = rentables.list_active(db)
    if not things:
        return en.CHAT_RENT_NOTHING_CONFIGURED
    return en.CHAT_RENT_UNKNOWN.format(words=words, names=", ".join(t.name for t in things))


# --- times ---------------------------------------------------------------------


@dataclass(frozen=True)
class Span:
    starts_at: datetime  # UTC
    ends_at: datetime | None  # UTC; None: no end


def read_time(value: str, tz: ZoneInfo, now: datetime, after: datetime | None = None) -> datetime:
    """ "friday 14:00" or "2026-12-07 14:00" in the community's time zone, as UTC. A day
    of the week is the first one after `after`, or after now."""
    clock = _CLOCK.fullmatch(value) if after is not None else None
    if clock:
        # "18:00 to 20:00": the same day, or past midnight.
        value = f"{after.astimezone(tz):%A} {clock.group(1)}".lower()
    m = _WHEN.fullmatch(value)
    if m is None:
        raise ValueError(en.CHAT_RENT_TIME_FORMAT.format(value=value))
    named, hour, minute = m.group(1), int(m.group(2)), int(m.group(3))
    if hour > 23 or minute > 59:
        raise ValueError(en.CHAT_RENT_TIME_FORMAT.format(value=value))
    is_weekday = days.is_weekday(named)
    earliest = after if after is not None and is_weekday else now
    day = days.read_day(named, earliest.astimezone(tz).date())
    found = datetime.combine(day, time(hour, minute), tz)
    if is_weekday and found <= earliest:
        found = datetime.combine(day + timedelta(days=1 if clock else 7), time(hour, minute), tz)
    return found.astimezone(UTC)


def read_span(start: str, until: str | None, now: datetime, tz: ZoneInfo) -> Span:
    """From `start` ("now" or a time) until `until` (a time, or None for no end)."""
    starts_at = (
        now.replace(second=0, microsecond=0)
        if start.strip().casefold() == "now"
        else read_time(start, tz, now)
    )
    return Span(starts_at, read_time(until, tz, now, after=starts_at) if until else None)


# --- what is going on ------------------------------------------------------------


def _who(b: Rental) -> str:
    return members.member_name(b.member)


def _when(b: Rental, tz: ZoneInfo) -> str:
    return when_range(b.starts_at, b.ends_at, tz)


def _at(t: datetime, now: datetime, tz: ZoneInfo) -> str:
    """ "16:00" today, else "Wed 9 Dec 2026, 16:00"."""
    local = t.astimezone(tz)
    if local.date() == now.astimezone(tz).date():
        return f"{local:%H:%M}"
    return when_range(t, None, tz).removeprefix("from ")


def _details(note: str | None, destination: str | None) -> str:
    out = ""
    if destination:
        out += en.CHAT_RENT_DEST.format(destination=destination)
    if note:
        out += en.CHAT_RENT_NOTE.format(note=note)
    return out


def describe(thing: Rentable) -> str:
    where = en.CHAT_RENT_WHERE.format(location=thing.location) if thing.location else ""
    return f"{thing.name} ({en.CHAT_RENT_TYPES[thing.type]}{where})"


def about(db: Session, thing: Rentable, now: datetime, tz: ZoneInfo) -> str:
    """Everything about one thing: what it is, who has it, who had it last, what's next."""
    lines = [describe(thing) + "."]
    if not thing.is_active:
        lines.append(en.RENTAL_ARCHIVED.format(name=thing.name).capitalize() + ".")
        return " ".join(lines)
    holders = cal.who_has(db, thing, now)
    if holders:
        lines += [
            en.CHAT_RENT_WITH_NOW.format(name=thing.name, who=_who(b), when=_when(b, tz))
            for b in holders
        ]
    else:
        lines.append(en.CHAT_RENT_FREE_NOW.format(name=thing.name))
        last = cal.last_holder(db, thing, now)
        if last is not None:
            until = _at(last.blocks_until, now, tz)
            lines.append(en.CHAT_RENT_LAST.format(who=_who(last), when=until))
    following = cal.next_rental(db, thing, now)
    if following is not None:
        lines.append(en.CHAT_RENT_NEXT.format(who=_who(following), when=_when(following, tz)))
    return " ".join(lines)


def listing(db: Session, now: datetime, tz: ZoneInfo) -> str:
    things = rentables.list_active(db)
    if not things:
        return en.CHAT_RENT_NOTHING_CONFIGURED
    return en.CHAT_RENT_LIST.format(lines="\n".join(f"- {about(db, t, now, tz)}" for t in things))


def open_rentals(db: Session, member: User, now: datetime) -> list[Rental]:
    """The sender's rentals that haven't ended: upcoming or running."""
    q = (
        select(Rental)
        .where(
            Rental.user_id == member.id,
            Rental.cancelled_at.is_(None),
            Rental.blocks_until > now,
        )
        .order_by(Rental.starts_at, Rental.id)
    )
    return list(db.scalars(q))


def _line(b: Rental, tz: ZoneInfo) -> str:
    return f"- #{b.id} {b.rentable.name}, {_when(b, tz)}{_details(b.note, b.destination)}"


def mine(db: Session, member: User, now: datetime, tz: ZoneInfo) -> str:
    lines = [_line(b, tz) for b in open_rentals(db, member, now)]
    return en.CHAT_RENT_MINE.format(lines="\n".join(lines)) if lines else en.CHAT_RENT_MINE_NONE


def next_free(
    db: Session, thing: Rentable, starts_at: datetime, ends_at: datetime | None, now: datetime
) -> tuple[datetime, datetime | None] | None:
    """The nearest time from `starts_at` on when `thing` is free for as long as asked."""
    tz = community.timezone(db)
    blocks = cal.end_for(db, starts_at, ends_at)
    length = blocks - starts_at
    whole_days = (
        ends_at is not None
        and starts_at.astimezone(tz).time() == time(0)
        and ends_at.astimezone(tz).time() == time(0)
    )
    t = starts_at
    for _ in range(FREE_SLOT_TRIES):
        in_way = cal.overlapping(db, thing, t, t + length)
        if not in_way:
            return t, None if ends_at is None else t + (ends_at - starts_at)
        t = max(b.blocks_until for b in in_way)
        if whole_days:
            local = t.astimezone(tz)
            if local.time() != time(0):
                t = datetime.combine(local.date() + timedelta(days=1), time(0), tz).astimezone(UTC)
        if t > now + cal.MAX_AHEAD:
            return None
    return None


def _busy_line(thing: Rentable, blocking: list[Rental], tz: ZoneInfo) -> str:
    first = blocking[0] if blocking else None
    if first is None:
        return en.RENTAL_CONFLICT.format(name=thing.name)
    return en.CHAT_RENT_BUSY.format(name=thing.name, who=_who(first), when=_when(first, tz))


def busy(
    db: Session,
    member: User,
    thing: Rentable,
    span: Span,
    blocking: list[Rental],
    now: datetime,
) -> str:
    """Who has `thing` then, and when it is free next for as long."""
    tz = community.timezone(db)
    if blocking and blocking[0].user_id == member.id:
        return en.CHAT_RENT_YOURS_ALREADY.format(name=thing.name, when=_when(blocking[0], tz))
    line = _busy_line(thing, blocking, tz)
    slot = next_free(db, thing, span.starts_at, span.ends_at, now)
    if slot is None:
        return en.CHAT_RENT_NO_SLOT.format(busy=line)
    return en.CHAT_RENT_FREE_FROM.format(busy=line, when=when_range(*slot, tz))


# --- acting as the member ----------------------------------------------------------


def rent(
    db: Session,
    member: User,
    thing: Rentable,
    span: Span,
    note: str | None,
    destination: str | None,
    now: datetime,
) -> str:
    tz = community.timezone(db)
    if not thing.is_active:
        return en.RENTAL_ARCHIVED.format(name=thing.name).capitalize() + "."
    if thing.type != "vehicle":
        destination = None
    try:
        rental = cal.rent(
            db,
            member,
            thing,
            span.starts_at,
            span.ends_at,
            channel="matrix",
            note=note or None,
            destination=destination or None,
            now=now,
        )
    except cal.Conflict as e:
        db.rollback()
        return busy(db, member, thing, span, e.blocking, now)
    except cal.RentalError as e:
        db.rollback()
        return en.CHAT_RENT_REFUSED.format(reason=str(e))
    db.commit()
    hint = en.CHAT_RENT_LONGER_HINT if rental.starts_at <= now else en.CHAT_RENT_UNDO_HINT
    details = _details(rental.note, rental.destination)
    if span.ends_at is None and rental.starts_at <= now:
        # No end given: say at once when the community's rental length ends it.
        until = _at(rental.ends_at, now, tz)
        reply = en.CHAT_RENT_DONE_UNTIL.format(name=thing.name, until=until, details=details)
    else:
        reply = en.CHAT_RENT_DONE.format(name=thing.name, when=_when(rental, tz), details=details)
    return f"{reply} {hint}"


def pick(
    db: Session,
    member: User,
    words: str,
    rental_number: int | None,
    candidates: list[Rental],
    none_msg: str,
) -> Rental | str:
    """The one rental of the member's that is meant, or what to tell the model instead."""
    tz = community.timezone(db)
    if rental_number is not None:
        b = cal.get(db, rental_number)
        if b is None or b.user_id != member.id:
            return en.CHAT_RENT_NOT_YOURS.format(ref=rental_number)
        return b
    thing = thing_named(db, words)
    if isinstance(thing, str):
        return thing
    candidates = [b for b in candidates if b.rentable_id == thing.id]
    if not candidates:
        return none_msg.format(name=thing.name)
    if len(candidates) > 1:
        return en.CHAT_RENT_SEVERAL.format(lines="\n".join(_line(b, tz) for b in candidates))
    return candidates[0]


def give_back(db: Session, member: User, rental: Rental, now: datetime) -> str:
    try:
        cal.return_item(db, member, rental, now=now)
    except cal.RentalError as e:
        db.rollback()
        return en.CHAT_RENT_REFUSED.format(reason=str(e))
    db.commit()
    return en.CHAT_RENT_RETURNED.format(
        name=rental.rentable.name, took=_took(now - rental.starts_at)
    )


def _took(d: timedelta) -> str:
    minutes = max(1, int(d.total_seconds() // 60))
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    return f"{hours // 24} days"


def cancel(db: Session, member: User, rental: Rental, now: datetime) -> str:
    tz = community.timezone(db)
    if rental.starts_at <= now:
        return en.CHAT_RENT_ALREADY_STARTED.format(name=rental.rentable.name.lower())
    try:
        cal.cancel(db, member, rental, now=now)
    except cal.RentalError as e:
        db.rollback()
        return en.CHAT_RENT_REFUSED.format(reason=str(e))
    db.commit()
    return en.CHAT_RENT_CANCELLED.format(name=rental.rentable.name, when=_when(rental, tz))


def change_end(db: Session, member: User, rental: Rental, ends_at: datetime, now: datetime) -> str:
    tz = community.timezone(db)
    if ends_at <= rental.starts_at:
        return en.CHAT_RENT_REFUSED.format(reason=en.RENTAL_END_BEFORE_START)
    try:
        cal.change(db, member, rental, ends_at=ends_at, now=now)
    except cal.Conflict as e:
        db.rollback()
        return en.CHAT_RENT_CHANGE_BUSY.format(busy=_busy_line(rental.rentable, e.blocking, tz))
    except cal.RentalError as e:
        db.rollback()
        return en.CHAT_RENT_REFUSED.format(reason=str(e))
    db.commit()
    return en.CHAT_RENT_CHANGED.format(name=rental.rentable.name, when=_when(rental, tz))
