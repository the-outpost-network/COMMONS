"""The board's plan: every place to sleep, night by night, with who is where.

One row for each bed and community tent, grouped by space, and for each space with
camping or parking spots a row of how many are used, followed by the tents and vans
members bring there. A cell holds the bookings of that place on that night; a
request is marked as one. Above it, how many people sleep on the property each
night: confirmed ones, and those still asking.

Only reading: confirming, declining and moving go through `app.bookings.bookings`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import members
from app.bookings import bookings, places
from app.bookings.models import Booking, BookingPlace
from app.i18n import en


@dataclass(frozen=True)
class Stayer:
    """A booking in a cell: who, how many, and whether it is still a request."""

    booking_id: int
    name: str
    people: int
    requested: bool
    where: str = ""


@dataclass
class Row:
    label: str
    detail: str = ""
    # "place" rows hold bookings; "spots" rows count used spots against `spots`.
    kind: str = "place"
    spots: int = 0
    cells: dict[date, list[Stayer]] = field(default_factory=dict)
    used: dict[date, int] = field(default_factory=dict)


@dataclass
class Group:
    title: str
    rows: list[Row]


@dataclass(frozen=True)
class Night:
    night: date
    confirmed: int
    requested: int


@dataclass
class Plan:
    nights: list[Night]
    groups: list[Group]


def _nights(first: date, count: int) -> list[date]:
    return [first + timedelta(days=i) for i in range(count)]


def _holding(db: Session, first: date, last_exclusive: date) -> list[BookingPlace]:
    return list(
        db.scalars(
            select(BookingPlace)
            .join(Booking)
            .where(
                Booking.cancelled_at.is_(None),
                Booking.declined_at.is_(None),
                Booking.arrives_on < last_exclusive,
                Booking.leaves_on > first,
            )
            .order_by(Booking.arrives_on, Booking.id, BookingPlace.id)
        )
    )


def _stayer(row: BookingPlace, where: str = "") -> Stayer:
    booking = row.booking
    return Stayer(
        booking.id,
        members.member_name(booking.member) if booking.member else en.PLAN_SOMEONE,
        row.people,
        booking.confirmed_at is None,
        where,
    )


def _fill(target: Row, row: BookingPlace, nights: list[date], where: str = "") -> None:
    for night in nights:
        if row.booking.arrives_on <= night < row.booking.leaves_on:
            target.cells.setdefault(night, []).append(_stayer(row, where))


def _spots(n: int) -> str:
    return en.PLAN_ONE_SPOT if n == 1 else en.PLAN_SPOTS.format(n=n)


def _spots_row(label: str, total: int, nights: list[date]) -> Row:
    return Row(label, kind="spots", spots=total, used=dict.fromkeys(nights, 0))


def plan(db: Session, first: date, count: int) -> Plan:
    """The plan for `count` nights from `first`."""
    nights = _nights(first, count)
    last_exclusive = first + timedelta(days=count)
    rows = _holding(db, first, last_exclusive)
    groups: list[Group] = []

    beds = places.beds_by_space(db)
    spaces = [s for s in places.spaces(db) if s.archived_at is None]
    bed_rows: dict[int, Row] = {}
    for space in spaces:
        active = [b for b in beds.get(space.id, []) if b.is_active]
        if not active:
            continue
        group = Group(space.name, [])
        for bed in active:
            bed_rows[bed.id] = Row(bed.name, en.PLAN_SLEEPS.format(n=bed.capacity))
            group.rows.append(bed_rows[bed.id])
        groups.append(group)

    tent_rows: dict[int, Row] = {}
    tents = places.community_tents(db)
    if tents:
        group = Group(en.PLAN_COMMUNITY_TENTS, [])
        for tent in tents:
            tent_rows[tent.id] = Row(
                tent.name,
                en.PLAN_TENT_DETAIL.format(n=tent.capacity, spots=_spots(tent.spots_needed)),
            )
            group.rows.append(tent_rows[tent.id])
        groups.append(group)

    spot_groups: dict[int, tuple[Group, Row | None, Row | None]] = {}
    for space in spaces:
        if not (space.camping_spots or space.parking_spots):
            continue
        camping = (
            _spots_row(en.PLAN_CAMPING_SPOTS, space.camping_spots, nights)
            if space.camping_spots
            else None
        )
        parking = (
            _spots_row(en.PLAN_PARKING_SPOTS, space.parking_spots, nights)
            if space.parking_spots
            else None
        )
        group = Group(space.name, [r for r in (camping, parking) if r is not None])
        spot_groups[space.id] = (group, camping, parking)
        groups.append(group)

    brought: dict[tuple[str, int, int], Row] = {}
    for row in rows:
        if row.bed_id is not None and row.bed_id in bed_rows:
            _fill(bed_rows[row.bed_id], row, nights)
            continue
        if row.space_id is None or row.space_id not in spot_groups:
            continue
        group, camping, parking = spot_groups[row.space_id]
        here = [n for n in nights if row.booking.arrives_on <= n < row.booking.leaves_on]
        if row.van_id is not None:
            if parking is not None:
                for night in here:
                    parking.used[night] += 1
        elif camping is not None:
            spots = row.tent.spots_needed if row.tent is not None else 1
            for night in here:
                camping.used[night] += spots
        if row.tent_id is not None and row.tent_id in tent_rows:
            _fill(tent_rows[row.tent_id], row, nights, where=row.space.name)
            continue
        _add_brought(brought, group, row, nights)
    return Plan(_people(db, nights, rows), groups)


def _add_brought(
    brought: dict[tuple[str, int, int], Row], group: Group, row: BookingPlace, nights: list[date]
) -> None:
    """A member's own tent or van gets a row under the space it needs."""
    if row.van is not None:
        key, label = ("van", row.van.id, row.space_id), row.van.name
        detail = en.PLAN_OWN_VAN
    elif row.tent is not None:
        key, label = ("tent", row.tent.id, row.space_id), row.tent.name
        detail = en.PLAN_OWN_TENT.format(spots=_spots(row.tent.spots_needed))
    else:
        key, label, detail = ("space", row.booking_id, row.space_id), en.PLAN_ON_SPACE, ""
    target = brought.get(key)
    if target is None:
        target = brought[key] = Row(label, detail)
        group.rows.append(target)
    _fill(target, row, nights)


def _people(db: Session, nights: list[date], rows: list[BookingPlace]) -> list[Night]:
    confirmed = bookings.people_per_night(db, nights[0], nights[-1])
    asking = dict.fromkeys(nights, 0)
    for row in rows:
        if row.booking.confirmed_at is not None:
            continue
        for night in nights:
            if row.booking.arrives_on <= night < row.booking.leaves_on:
                asking[night] += row.people
    return [Night(n, confirmed[n], asking[n]) for n in nights]
