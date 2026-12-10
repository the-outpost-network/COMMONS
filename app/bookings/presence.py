"""Who is on the property on which days, as each person may see it.

Every page, the phone link and the chat read it from here, so they show the same:

| | Every member | The member, the board and admins |
|---|---|---|
| Who is there on which days, and how many people | yes | yes |
| Requests that are not confirmed | no | yes |
| Where someone sleeps, and the note | only places they offer to share | yes |

"The board" is whoever may confirm bookings. A shared chat room and the community
room see what every member sees (`viewer=None`), whoever asks there.

A stay covers its days from the day of arriving to the day of leaving, both
included: someone leaving on Friday is still there on Friday. Once someone has said
they arrived or left, that day counts instead of the planned one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.base import community, members
from app.base.models import User
from app.bookings import bookings
from app.bookings.models import Booking, BookingPlace
from app.bookings.permissions import CONFIRM_BOOKINGS
from app.i18n import en


@dataclass(frozen=True)
class Here:
    """One stay as the viewer may see it."""

    booking_id: int
    name: str
    people: int
    first: date  # the day they arrive (or did)
    last: date  # the day they leave (or did)
    requested: bool
    mine: bool
    # Empty when the viewer may not see where they sleep or the note.
    where: tuple[str, ...] = ()
    note: str | None = None

    def arrives(self, day: date) -> bool:
        return day == self.first

    def leaves(self, day: date) -> bool:
        return day == self.last


def sees_everything(viewer: User | None) -> bool:
    return viewer is not None and viewer.may(CONFIRM_BOOKINGS)


def _days(db: Session, booking: Booking) -> tuple[date, date]:
    tz = community.timezone(db)
    first = booking.arrived_at.astimezone(tz).date() if booking.arrived_at else booking.arrives_on
    last = booking.left_at.astimezone(tz).date() if booking.left_at else booking.leaves_on
    return first, max(first, last)


def _seen(db: Session, booking: Booking, viewer: User | None, board: bool) -> Here | None:
    mine = viewer is not None and booking.user_id == viewer.id
    requested = not booking.is_confirmed
    if requested and not (mine or board):
        return None
    first, last = _days(db, booking)
    name = members.member_name(booking.member) if booking.member else en.PLAN_SOMEONE
    if mine or board:
        shown: list[BookingPlace] = list(booking.places)
        note = booking.note
    else:
        shown = [p for p in booking.places if p.open_to_share]
        note = booking.note if shown else None
    return Here(
        booking_id=booking.id,
        name=name,
        people=booking.people,
        first=first,
        last=last,
        requested=requested,
        mine=mine,
        where=tuple(bookings.place_name(p) for p in shown),
        note=note,
    )


def stays(db: Session, first: date, last: date, viewer: User | None) -> list[Here]:
    """The stays on any day from `first` to `last` that `viewer` may see, earliest first."""
    board = sees_everything(viewer)
    found = db.scalars(
        select(Booking)
        .where(
            Booking.cancelled_at.is_(None),
            Booking.declined_at.is_(None),
            # A year each side: saying when they arrived or left can move a stay.
            Booking.arrives_on <= last + timedelta(days=366),
            Booking.leaves_on >= first - timedelta(days=366),
        )
        .options(selectinload(Booking.places), selectinload(Booking.member))
        .order_by(Booking.arrives_on, Booking.id)
    )
    out = []
    for booking in found:
        here = _seen(db, booking, viewer, board)
        if here is not None and here.first <= last and here.last >= first:
            out.append(here)
    return sorted(out, key=lambda h: (h.first, h.name.casefold(), h.booking_id))


def by_day(db: Session, first: date, last: date, viewer: User | None) -> dict[date, list[Here]]:
    """Every day from `first` to `last`, with the stays on it that `viewer` may see."""
    days = {first + timedelta(days=i): [] for i in range((last - first).days + 1)}
    for here in stays(db, first, last, viewer):
        day = max(here.first, first)
        while day <= min(here.last, last):
            days[day].append(here)
            day += timedelta(days=1)
    return days


def mine(db: Session, member: User, since: date) -> list[Booking]:
    """The member's own stays that end on `since` or later, requests included."""
    return [
        b
        for b in reversed(bookings.of_member(db, member))
        if b.holds_places and _days(db, b)[1] >= since
    ]
