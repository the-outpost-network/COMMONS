"""What is free to sleep in: for some days and some people, on the web and in chat.

An option is one way to sleep everyone: one bed, tent or van they all fit in, or
several beds of one room when no single bed is big enough. Only places free on
every night are offered, and tents and vans only on spaces with spots left on every
night. When nothing is free, `nearest` finds the closest days, as long as the stay,
when something is. Booking still goes through `app.bookings.bookings`, which checks
it all again with the places locked.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base.models import Space, User
from app.bookings import bookings, places
from app.bookings.bookings import Place
from app.bookings.models import Bed, Booking, BookingPlace, Tent, Van
from app.i18n import en

# How far `nearest` looks, before and after the days asked for.
LOOK_BACK = timedelta(days=14)
LOOK_AHEAD = timedelta(days=60)


@dataclass(frozen=True)
class Option:
    """One way to sleep everyone; `key` names it in a form or a tool answer."""

    key: str
    places: tuple[Place, ...]
    label: str


@dataclass(frozen=True)
class Shared:
    """A place someone offered to share, with room left on some of the nights."""

    member: User
    name: str
    arrives_on: date
    leaves_on: date
    room: int


class _Nights:
    """Which bed, tent and van is taken, and how many spots each space has used, per night."""

    def __init__(self, db: Session, first: date, last_exclusive: date, without: int | None):
        self.taken: dict[tuple[str, int], set[date]] = {}
        self.camping: dict[tuple[int, date], int] = {}
        self.parking: dict[tuple[int, date], int] = {}
        rows = db.scalars(
            select(BookingPlace)
            .join(Booking)
            .where(
                Booking.cancelled_at.is_(None),
                Booking.declined_at.is_(None),
                Booking.arrives_on < last_exclusive,
                Booking.leaves_on > first,
                Booking.id != (without or 0),
            )
        )
        for row in rows:
            for night in _nights(row.booking.arrives_on, row.booking.leaves_on):
                for kind, row_id in (
                    ("bed", row.bed_id),
                    ("tent", row.tent_id),
                    ("van", row.van_id),
                ):
                    if row_id is not None:
                        self.taken.setdefault((kind, row_id), set()).add(night)
                if row.space_id is None:
                    continue
                if row.van_id is not None:
                    self.parking[row.space_id, night] = (
                        self.parking.get((row.space_id, night), 0) + 1
                    )
                else:
                    spots = row.tent.spots_needed if row.tent is not None else 1
                    key = (row.space_id, night)
                    self.camping[key] = self.camping.get(key, 0) + spots

    def free(self, kind: str, row_id: int, arrives_on: date, leaves_on: date) -> bool:
        taken = self.taken.get((kind, row_id), ())
        return not any(night in taken for night in _nights(arrives_on, leaves_on))

    def camping_left(self, space: Space, arrives_on: date, leaves_on: date) -> int:
        return min(
            space.camping_spots - self.camping.get((space.id, n), 0)
            for n in _nights(arrives_on, leaves_on)
        )

    def parking_left(self, space: Space, arrives_on: date, leaves_on: date) -> int:
        return min(
            space.parking_spots - self.parking.get((space.id, n), 0)
            for n in _nights(arrives_on, leaves_on)
        )


def _nights(arrives_on: date, leaves_on: date) -> Iterable[date]:
    night = arrives_on
    while night < leaves_on:
        yield night
        night += timedelta(days=1)


@dataclass(frozen=True)
class _Stock:
    """Every place that can be offered, read once."""

    beds: list[Bed]
    tents: list[Tent]
    vans: list[Van]
    spaces: list[Space]

    @classmethod
    def read(cls, db: Session, member: User | None) -> _Stock:
        beds = [
            b
            for row in places.beds_by_space(db).values()
            for b in row
            if b.is_active and b.space.archived_at is None
        ]
        tents = [t for t in places.community_tents(db) if t.is_active]
        vans: list[Van] = []
        if member is not None:
            tents += places.own_tents(db, member)
            vans = places.own_vans(db, member)
        return cls(beds, tents, vans, places.camping_spaces(db))


def _options(stock: _Stock, nights: _Nights, arrives_on: date, leaves_on: date, people: int):
    found: list[Option] = []
    free_beds = [b for b in stock.beds if nights.free("bed", b.id, arrives_on, leaves_on)]
    for bed in free_beds:
        if bed.capacity >= people:
            found.append(
                Option(
                    f"bed:{bed.id}",
                    (Place(people, bed=bed),),
                    en.BOOKING_IN_BED.format(bed=bed.name, space=bed.space.name),
                )
            )
    if not found:
        found += _beds_together(free_beds, people)
    for tent in stock.tents:
        if tent.capacity < people or not nights.free("tent", tent.id, arrives_on, leaves_on):
            continue
        for space in stock.spaces:
            if nights.camping_left(space, arrives_on, leaves_on) >= tent.spots_needed:
                label = en.BOOKING_OWN_TENT if tent.owner_id else en.BOOKING_IN_TENT
                found.append(
                    Option(
                        f"tent:{tent.id}@{space.id}",
                        (Place(people, space=space, tent=tent),),
                        label.format(tent=tent.name, space=space.name),
                    )
                )
    for van in stock.vans:
        if van.capacity < people or not nights.free("van", van.id, arrives_on, leaves_on):
            continue
        for space in stock.spaces:
            if nights.parking_left(space, arrives_on, leaves_on) >= 1:
                found.append(
                    Option(
                        f"van:{van.id}@{space.id}",
                        (Place(people, space=space, van=van),),
                        en.BOOKING_OWN_VAN.format(van=van.name, space=space.name),
                    )
                )
    return found


def _beds_together(free_beds: list[Bed], people: int) -> list[Option]:
    """For each room, the fewest of its free beds that sleep everyone, biggest first."""
    by_space: dict[int, list[Bed]] = {}
    for bed in free_beds:
        by_space.setdefault(bed.space_id, []).append(bed)
    found = []
    for beds in by_space.values():
        chosen, left = [], people
        for bed in sorted(beds, key=lambda b: (-b.capacity, b.name)):
            if left <= 0:
                break
            chosen.append(Place(min(bed.capacity, left), bed=bed))
            left -= bed.capacity
        if left > 0:
            continue
        found.append(
            Option(
                "beds:" + ",".join(str(p.bed.id) for p in chosen),
                tuple(chosen),
                en.BOOKING_IN_BEDS.format(
                    beds=", ".join(p.bed.name for p in chosen), space=beds[0].space.name
                ),
            )
        )
    return found


def options(
    db: Session,
    member: User | None,
    arrives_on: date,
    leaves_on: date,
    people: int,
    *,
    without: Booking | None = None,
) -> list[Option]:
    """Every way to sleep `people` on all these nights. `without`: a booking being
    changed, whose own places count as free."""
    if leaves_on <= arrives_on or people < 1:
        return []
    nights = _Nights(db, arrives_on, leaves_on, without.id if without else None)
    return _options(_Stock.read(db, member), nights, arrives_on, leaves_on, people)


def nearest(
    db: Session,
    member: User | None,
    arrives_on: date,
    leaves_on: date,
    people: int,
    *,
    without: Booking | None = None,
) -> tuple[date, date] | None:
    """The closest days, as many nights as asked for, when something is free."""
    length = leaves_on - arrives_on
    first = max(arrives_on - LOOK_BACK, bookings.today(db))
    last = arrives_on + LOOK_AHEAD
    if length.days < 1 or first > last:
        return None
    nights = _Nights(db, first, last + length, without.id if without else None)
    stock = _Stock.read(db, member)
    starts = sorted(
        (first + timedelta(days=i) for i in range((last - first).days + 1)),
        key=lambda d: (abs((d - arrives_on).days), d),
    )
    for start in starts:
        if start != arrives_on and _options(stock, nights, start, start + length, people):
            return start, start + length
    return None


def find(
    db: Session, member: User | None, key: str, arrives_on: date, leaves_on: date, people: int,
    *, without: Booking | None = None,
) -> Option | None:  # fmt: skip
    """The option a form or a tool named, if it is still free."""
    for option in options(db, member, arrives_on, leaves_on, people, without=without):
        if option.key == key:
            return option
    return None


def shared(db: Session, member: User | None, arrives_on: date, leaves_on: date) -> list[Shared]:
    """Places others offered to share, with room left, on any of these nights."""
    rows = db.scalars(
        select(BookingPlace)
        .join(Booking)
        .where(
            BookingPlace.open_to_share.is_(True),
            Booking.cancelled_at.is_(None),
            Booking.declined_at.is_(None),
            Booking.user_id.is_not(None),
            Booking.user_id != (member.id if member else 0),
            Booking.arrives_on < leaves_on,
            Booking.leaves_on > arrives_on,
        )
        .order_by(Booking.arrives_on, BookingPlace.id)
    )
    found = []
    for row in rows:
        sleeps_in = row.bed or row.tent or row.van
        if sleeps_in is None or sleeps_in.capacity <= row.people:
            continue
        found.append(
            Shared(
                row.booking.member,
                sleeps_in.name,
                row.booking.arrives_on,
                row.booking.leaves_on,
                sleeps_in.capacity - row.people,
            )
        )
    return found
