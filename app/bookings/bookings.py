"""Bookings: who stays on the property from which night to which day, and where.

The web pages and the chat call these functions, with the same checks. Callers
commit. Days are the community's days (its time zone): a booking covers the nights
from `arrives_on` up to the night before `leaves_on`.

- A booking has a place for each of its people: a bed, one of the community's
  tents or the member's own tent on a space with camping spots, or the member's
  van on a space with a parking spot. People must fit in the bed, tent or van, and
  tents and vans in the spots the space has left on every night.
- A bed, a tent and a van hold one booking per night.
- A booking is a request until someone who may confirm bookings confirms it; a
  community can book without confirmation (`BookingSettings`). A request holds its
  places. Declining needs a reason. Declining or cancelling frees the places.
- Changing the days, a place or adding people makes a confirmed booking a request
  again; fewer people or leaving earlier does not.
- The board can book for another member, and move a booking to another place for
  the same days; the member is told of both.
- Who is told what (`app.bookings.messages` writes the facts): a request, and a
  change or cancellation by a member, go to everyone who may confirm; a
  confirmation or a refusal goes to the member, and to the others who were told
  of the request, so nobody answers it twice.

Two bookings at the same moment: the database refuses a member's second booking at
the same time (`ex_booking_overlap`), and every place a booking takes is locked
before it is checked, so of two people booking the last bed one gets it and the
other is told it is taken.

Bookings are not written to the decision record: it can never be changed, and the
names of a booking are removed after a while (`remove_old_names`).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.base import community, members
from app.base.models import ConfigKV, Space, User, utcnow
from app.bookings.models import (
    NOTE_MAX,
    OVERLAP_CONSTRAINT,
    REASON_MAX,
    Bed,
    Booking,
    BookingPlace,
    Tent,
    Van,
)
from app.bookings.permissions import BOOK, BOOK_FOR_OTHERS, CONFIRM_BOOKINGS
from app.i18n import en
from app.notifications import outbox
from app.notifications.models import Notification

SETTINGS_KEY = "bookings"
MOVED = "booking.moved"
REQUESTED = "booking.requested"
STILL_WAITING = "booking.still_waiting"
CHANGED = "booking.changed"
CANCELLED = "booking.cancelled"
CONFIRMED = "booking.confirmed"
DECLINED = "booking.declined"
ANSWERED = "booking.answered"
BOOKED_FOR = "booking.booked_for"
SOON = "booking.soon"
LEAVING = "booking.leaving"
# To the member, when someone else changed or cancelled their stay.
YOURS_CHANGED = "booking.yours_changed"
YOURS_CANCELLED = "booking.yours_cancelled"
MAX_AHEAD = timedelta(days=2 * 366)


class BookingSettings(BaseModel):
    """How bookings work in this community (config key `bookings`)."""

    model_config = ConfigDict(extra="forbid")

    # Every booking needs a confirmation; without, a booking counts at once.
    needs_confirmation: bool = True
    # The names of a booking are removed this many days after the day of leaving.
    names_kept_days: int = Field(default=365, ge=30, le=10 * 366)
    # On the day of arriving and of leaving, COMMONS asks from this time whether the
    # member has arrived or left (HH:MM, the community's time).
    asks_at: str = Field(default="19:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    # The board is reminded once of a request that has waited this many days.
    reminds_board_after_days: int = Field(default=2, ge=1, le=30)
    # The member is told where they sleep, with the checklist, this many days ahead.
    tells_before_arrival_days: int = Field(default=2, ge=1, le=14)
    # The COMMONS room hears once a week who is coming (0 Monday to 6 Sunday); None: never.
    weekly_post_on: int | None = Field(default=0, ge=0, le=6)


def settings(db: Session) -> BookingSettings:
    row = db.get(ConfigKV, SETTINGS_KEY)
    return BookingSettings() if row is None else BookingSettings.model_validate(row.value_json)


class BookingError(ValueError):
    """A rule was broken; the message can be shown as it is."""


class NotAllowed(BookingError):
    pass


class Taken(BookingError):
    """A place, or the member, is already booked on some of these nights."""


@dataclass(frozen=True)
class Place:
    """Where some of the people sleep: a bed, or a tent or a van on a space."""

    people: int
    bed: Bed | None = None
    space: Space | None = None
    tent: Tent | None = None
    van: Van | None = None
    open_to_share: bool = False

    @property
    def sleeps_in(self) -> Bed | Tent | Van | None:
        return self.bed or self.tent or self.van


@dataclass(frozen=True)
class Stay:
    """What is booked: the days, the places and a note."""

    arrives_on: date
    leaves_on: date
    places: tuple[Place, ...]
    note: str | None = None


# --- reading -----------------------------------------------------------------------


def today(db: Session, now: datetime | None = None) -> date:
    return (now or utcnow()).astimezone(community.timezone(db)).date()


def get(db: Session, booking_id: int) -> Booking | None:
    return db.get(Booking, booking_id)


def of_member(db: Session, member: User) -> list[Booking]:
    """The member's bookings, the latest stay first."""
    return list(
        db.scalars(
            select(Booking)
            .where(Booking.user_id == member.id)
            .order_by(Booking.arrives_on.desc(), Booking.id.desc())
        )
    )


def place_name(place: BookingPlace) -> str:
    """Where some of a booking's people sleep: "Bunk 1 in the Guest room"."""
    space = place.space_of
    if place.bed is not None:
        return en.BOOKING_BED_NAME.format(bed=place.bed.name, space=space.name)
    sleeps_in = place.tent or place.van
    if sleeps_in is None:
        return space.name
    return en.BOOKING_ON_SPACE.format(name=sleeps_in.name, space=space.name)


def _holding(first: date, last_exclusive: date):
    """Bookings that hold places on any night from `first` up to `last_exclusive`."""
    return (
        Booking.cancelled_at.is_(None),
        Booking.declined_at.is_(None),
        Booking.arrives_on < last_exclusive,
        Booking.leaves_on > first,
    )


def requests(db: Session) -> list[Booking]:
    """Bookings waiting for a confirmation, the earliest first."""
    return list(
        db.scalars(
            select(Booking)
            .where(
                Booking.confirmed_at.is_(None),
                Booking.declined_at.is_(None),
                Booking.cancelled_at.is_(None),
                Booking.leaves_on > today(db),
            )
            .order_by(Booking.arrives_on, Booking.id)
        )
    )


def upcoming_in(
    db: Session, *, bed: Bed | None = None, tent: Tent | None = None, space: Space | None = None
) -> list[Booking]:
    """Bookings not yet over that use this bed or tent, or anything in or on this space."""
    if bed is not None:
        uses = BookingPlace.bed_id == bed.id
    elif tent is not None:
        uses = BookingPlace.tent_id == tent.id
    elif space is not None:
        beds = select(Bed.id).where(Bed.space_id == space.id)
        uses = or_(BookingPlace.space_id == space.id, BookingPlace.bed_id.in_(beds))
    else:
        raise TypeError("upcoming_in needs a bed, a tent or a space")
    return list(
        db.scalars(
            select(Booking)
            .join(BookingPlace)
            .where(uses, Booking.cancelled_at.is_(None), Booking.declined_at.is_(None))
            .where(Booking.leaves_on > today(db))
            .order_by(Booking.arrives_on, Booking.id)
            .distinct()
        )
    )


def people_per_night(db: Session, first: date, last: date) -> dict[date, int]:
    """How many people sleep on the property each night from `first` to `last`.

    Counted from confirmed bookings; requests don't count. Once someone has said
    they arrived or left, the day they did counts instead of the planned one. Every
    night of the range is in the result, also those with nobody.
    """
    nights = {first + timedelta(days=i): 0 for i in range((last - first).days + 1)}
    if not nights:
        return nights
    tz = community.timezone(db)
    found = db.scalars(
        select(Booking)
        .where(Booking.confirmed_at.is_not(None))
        .where(*_holding(first - timedelta(days=366), last + timedelta(days=367)))
    )
    for booking in found:
        start = (
            booking.arrived_at.astimezone(tz).date() if booking.arrived_at else booking.arrives_on
        )
        end = booking.left_at.astimezone(tz).date() if booking.left_at else booking.leaves_on
        people = booking.people
        night = max(start, first)
        while night < end and night <= last:
            nights[night] += people
            night += timedelta(days=1)
    return nights


def known_people(db: Session, first: date, last: date) -> dict[date, int] | None:
    """`people_per_night` for other features; None while no stay was ever confirmed.

    Before the community uses bookings, "nobody" would be wrong: it isn't known.
    """
    if db.scalar(select(Booking.id).where(Booking.confirmed_at.is_not(None)).limit(1)) is None:
        return None
    return people_per_night(db, first, last)


# --- checks ------------------------------------------------------------------------


def _text(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    if any(ord(ch) < 32 and ch not in "\t\n\r" for ch in value):
        raise BookingError(en.BOOKING_NOTE_ONE_LINE)
    value = " ".join(value.split())
    if len(value) > limit:
        raise BookingError(en.BOOKING_TEXT_TOO_LONG.format(max=limit))
    return value or None


def _check_actor(actor: User, permission: str, refusal: str) -> None:
    if not actor.is_active:
        raise NotAllowed(en.BOOKING_DEACTIVATED)
    if not actor.may(permission):
        raise NotAllowed(refusal)


def _check_days(db: Session, arrives_on: date, leaves_on: date, now: datetime, *, moved: bool):
    if leaves_on <= arrives_on:
        raise BookingError(en.BOOKING_LEAVE_BEFORE_ARRIVAL)
    first_day = today(db, now)
    if moved and arrives_on < first_day:
        raise BookingError(en.BOOKING_IN_THE_PAST)
    if leaves_on <= first_day:
        raise BookingError(en.BOOKING_IN_THE_PAST)
    if leaves_on > first_day + MAX_AHEAD:
        raise BookingError(en.BOOKING_TOO_FAR)


def _check_place(place: Place, member: User | None) -> None:
    """The place exists, is offered, is the right kind and the people fit."""
    if place.people < 1:
        raise BookingError(en.BOOKING_NOBODY)
    if place.bed is not None:
        if place.space or place.tent or place.van:
            raise BookingError(en.BOOKING_ONE_PLACE)
        sleeps_in, capacity = place.bed, place.bed.capacity
        active = place.bed.is_active and place.bed.space.archived_at is None
    else:
        if place.space is None or (place.tent is None) == (place.van is None):
            raise BookingError(en.BOOKING_ONE_PLACE)
        sleeps_in = place.tent or place.van
        capacity = sleeps_in.capacity
        active = sleeps_in.archived_at is None and place.space.archived_at is None
        # A van, or a tent with an owner, is the member's own.
        owner = sleeps_in.owner_id
        brought = place.van is not None or owner is not None
        if brought and (member is None or owner != member.id):
            raise BookingError(en.BOOKING_NOT_THEIRS.format(name=sleeps_in.name))
    if not active:
        raise BookingError(en.BOOKING_ARCHIVED.format(name=sleeps_in.name))
    if place.people > capacity:
        raise BookingError(
            en.BOOKING_TOO_MANY.format(name=sleeps_in.name, people=place.people, fits=capacity)
        )


def _lock(db: Session, places: Iterable[Place]) -> None:
    """Lock every bed, tent, van and space the booking takes, always in the same order.

    Until the transaction ends, nobody else can book them: a second booking of the
    same place waits here and then sees the first one.
    """
    places = list(places)
    for table, ids in (
        (Space, {p.space.id if p.space else p.bed.space_id for p in places}),
        (Bed, {p.bed.id for p in places if p.bed}),
        (Tent, {p.tent.id for p in places if p.tent}),
        (Van, {p.van.id for p in places if p.van}),
    ):
        if ids:
            db.execute(
                select(table.id)
                .where(table.id.in_(sorted(ids)))
                .order_by(table.id)
                .with_for_update()
            ).all()


def _check_free(db: Session, stay: Stay, own_id: int | None) -> None:
    """No place is taken on any night of the stay, and tents and vans fit their space."""
    others = list(
        db.scalars(
            select(BookingPlace)
            .join(Booking)
            .where(*_holding(stay.arrives_on, stay.leaves_on))
            .where(Booking.id != (own_id or 0))
        )
    )
    for place in stay.places:
        for other in others:
            same = (
                (place.bed is not None and other.bed_id == place.bed.id)
                or (place.tent is not None and other.tent_id == place.tent.id)
                or (place.van is not None and other.van_id == place.van.id)
            )
            if same:
                raise Taken(en.BOOKING_PLACE_TAKEN.format(name=place.sleeps_in.name))
    for space in {p.space.id: p.space for p in stay.places if p.space}.values():
        _check_spots(stay, space, [o for o in others if o.space_id == space.id])


def _check_spots(stay: Stay, space: Space, others: list[BookingPlace]) -> None:
    mine = [p for p in stay.places if p.space is not None and p.space.id == space.id]
    camping = sum(p.tent.spots_needed for p in mine if p.tent)
    parking = sum(1 for p in mine if p.van)
    night = stay.arrives_on
    while night < stay.leaves_on:
        here = [o for o in others if o.booking.arrives_on <= night < o.booking.leaves_on]
        tents = camping + sum(
            o.tent.spots_needed if o.tent else 1 for o in here if o.van_id is None
        )
        vans = parking + sum(1 for o in here if o.van_id is not None)
        if camping and tents > space.camping_spots:
            raise Taken(en.BOOKING_NO_CAMPING_SPOTS.format(space=space.name, night=night))
        if parking and vans > space.parking_spots:
            raise Taken(en.BOOKING_NO_PARKING_SPOTS.format(space=space.name, night=night))
        night += timedelta(days=1)


def _check_stay(db: Session, stay: Stay, member: User | None) -> None:
    if not stay.places:
        raise BookingError(en.BOOKING_NO_PLACE)
    taken = [(type(p.sleeps_in), p.sleeps_in.id) for p in stay.places if p.sleeps_in]
    if len(set(taken)) != len(taken):
        raise BookingError(en.BOOKING_PLACE_TWICE)
    for place in stay.places:
        _check_place(place, member)


def _write(db: Session, booking: Booking, stay: Stay, apply) -> None:
    """Lock the places, check they are free, then write in a savepoint.

    The member's overlap is the database's (`ex_booking_overlap`).
    """
    _lock(db, stay.places)
    _check_free(db, stay, booking.id)
    try:
        with db.begin_nested():
            apply()
            db.flush()
    except IntegrityError as e:
        if getattr(getattr(e.orig, "diag", None), "constraint_name", None) != OVERLAP_CONSTRAINT:
            raise
        raise Taken(en.BOOKING_ALREADY_THERE) from None


def _place_rows(stay: Stay) -> list[BookingPlace]:
    return [
        BookingPlace(
            people=p.people,
            bed_id=p.bed.id if p.bed else None,
            space_id=p.space.id if p.space else None,
            tent_id=p.tent.id if p.tent else None,
            van_id=p.van.id if p.van else None,
            open_to_share=p.open_to_share,
        )
        for p in stay.places
    ]


# --- booking -----------------------------------------------------------------------


def counts_at_once(db: Session, actor: User) -> bool:
    """Whether a stay the actor books or changes needs nobody's confirmation: the
    community books without it, or the actor may confirm stays themselves."""
    return not settings(db).needs_confirmation or actor.may(CONFIRM_BOOKINGS)


def _confirmed_by_actor(db: Session, actor: User, booking: Booking, now: datetime) -> None:
    booking.confirmed_at = now
    booking.confirmed_by = actor.id if settings(db).needs_confirmation else None


def stay_text(booking: Booking) -> str:
    """A stay in words, as it is now: "from Monday 21 December to Wednesday 23 December
    2026 (2 nights), 1 person, sleeping in Single bed 1 in Guest room"."""
    nights = (booking.leaves_on - booking.arrives_on).days
    return en.BOOKING_STAY_FACTS.format(
        arrives=booking.arrives_on,
        leaves=booking.leaves_on,
        nights=en.BOOKINGS_ONE_NIGHT if nights == 1 else en.BOOKINGS_N_NIGHTS.format(n=nights),
        people=(
            en.BOOKINGS_ONE_PERSON
            if booking.people == 1
            else en.BOOKINGS_N_PEOPLE.format(n=booking.people)
        ),
        where=", ".join(place_name(p) for p in booking.places),
    )


def _tell_board(
    db: Session, kind: str, booking: Booking, actor: User, now: datetime, **details
) -> None:
    """Queue `kind` for everyone who may confirm bookings, except whoever did it."""
    for confirmer in members.who_may(db, CONFIRM_BOOKINGS):
        if confirmer.id != actor.id:
            outbox.queue(
                db, kind, user=confirmer, subject=("booking", booking.id), details=details, now=now
            )


def _told_of_request(db: Session, booking: Booking) -> set[int]:
    """Who was told of this booking's request, or reminded of it."""
    return set(
        db.scalars(
            select(Notification.user_id).where(
                Notification.subject_kind == "booking",
                Notification.subject_id == booking.id,
                Notification.kind.in_((REQUESTED, STILL_WAITING)),
            )
        )
    )


def _tell_decided(db: Session, booking: Booking, actor: User, kind: str, now: datetime) -> None:
    """The member hears the answer; the others told of the request hear who gave it."""
    subject = ("booking", booking.id)
    if booking.user_id is not None and booking.user_id != actor.id:
        outbox.queue(
            db, kind, user=booking.user_id, subject=subject, details={"by": actor.id}, now=now
        )
    for other in sorted(_told_of_request(db, booking) - {actor.id, booking.user_id}):
        outbox.queue(
            db, ANSWERED, user=other, subject=subject,
            details={"by": actor.id, "answer": kind}, now=now,
        )  # fmt: skip


def _tell_member(
    db: Session, kind: str, booking: Booking, actor: User, now: datetime, **details
) -> None:
    """The member hears what someone else did to their stay."""
    if booking.user_id is not None and booking.user_id != actor.id:
        subject = ("booking", booking.id)
        details = {"by": actor.id, **details}
        outbox.queue(db, kind, user=booking.user_id, subject=subject, details=details, now=now)


def book(
    db: Session,
    actor: User,
    stay: Stay,
    *,
    member: User | None = None,
    now: datetime | None = None,
) -> Booking:
    """Book `stay` for the actor, or, with the right to, for another member. A
    request until confirmed, unless it counts at once (`counts_at_once`)."""
    now = now or utcnow()
    if member is None or member.id == actor.id:
        member = actor
        _check_actor(actor, BOOK, en.BOOKING_NOT_ALLOWED)
    else:
        _check_actor(actor, BOOK_FOR_OTHERS, en.BOOKING_NOT_FOR_OTHERS)
        if not member.is_active:
            raise BookingError(en.BOOKING_MEMBER_DEACTIVATED)
    _check_days(db, stay.arrives_on, stay.leaves_on, now, moved=True)
    _check_stay(db, stay, member)
    booking = Booking(
        user_id=member.id,
        arrives_on=stay.arrives_on,
        leaves_on=stay.leaves_on,
        note=_text(stay.note, NOTE_MAX),
        created_at=now,
        created_by=actor.id,
        places=_place_rows(stay),
    )
    if counts_at_once(db, actor):
        _confirmed_by_actor(db, actor, booking, now)
    _write(db, booking, stay, lambda: db.add(booking))
    if booking.confirmed_at is None:
        _tell_board(db, REQUESTED, booking, actor, now)
    if member.id != actor.id:
        outbox.queue(
            db, BOOKED_FOR, user=member, subject=("booking", booking.id),
            details={"by": actor.id}, now=now,
        )  # fmt: skip
    return booking


def _may_change(actor: User, booking: Booking) -> None:
    if not actor.is_active:
        raise NotAllowed(en.BOOKING_DEACTIVATED)
    own = booking.user_id == actor.id
    if not (own and actor.may(BOOK)) and not actor.may(BOOK_FOR_OTHERS):
        raise NotAllowed(en.BOOKING_ONLY_YOURS)


def _still_holds(db: Session, booking: Booking, now: datetime) -> None:
    if booking.cancelled_at is not None:
        raise BookingError(en.BOOKING_CANCELLED)
    if booking.declined_at is not None:
        raise BookingError(en.BOOKING_DECLINED)
    if booking.leaves_on <= today(db, now) or booking.left_at is not None:
        raise BookingError(en.BOOKING_OVER)


def _needs_new_confirmation(booking: Booking, stay: Stay) -> bool:
    """Other days, another place or more people; fewer people or leaving earlier is fine."""
    if stay.arrives_on != booking.arrives_on or stay.leaves_on > booking.leaves_on:
        return True
    before = {(p.bed_id, p.tent_id, p.van_id, p.space_id): p.people for p in booking.places}
    after = {
        (
            p.bed.id if p.bed else None,
            p.tent.id if p.tent else None,
            p.van.id if p.van else None,
            p.space.id if p.space else None,
        ): p.people
        for p in stay.places
    }
    return any(where not in before or people > before[where] for where, people in after.items())


def change(
    db: Session, actor: User, booking: Booking, stay: Stay, *, now: datetime | None = None
) -> bool:
    """Change the days, places or note. Returns whether it needs a new confirmation."""
    now = now or utcnow()
    _may_change(actor, booking)
    _still_holds(db, booking, now)
    if stay.arrives_on != booking.arrives_on and booking.arrives_on < today(db, now):
        raise BookingError(en.BOOKING_STARTED)
    _check_days(
        db, stay.arrives_on, stay.leaves_on, now, moved=stay.arrives_on != booking.arrives_on
    )
    _check_stay(db, stay, booking.member)
    again = booking.confirmed_at is not None and _needs_new_confirmation(booking, stay)
    at_once = counts_at_once(db, actor)
    before, note_before = stay_text(booking), booking.note

    def apply() -> None:
        booking.places = _place_rows(stay)
        booking.arrives_on = stay.arrives_on
        booking.leaves_on = stay.leaves_on
        booking.note = _text(stay.note, NOTE_MAX)
        if at_once and (again or booking.confirmed_at is None):
            _confirmed_by_actor(db, actor, booking, now)
        elif again:
            booking.confirmed_at = None
            booking.confirmed_by = None

    _write(db, booking, stay, apply)
    if stay_text(booking) != before or booking.note != note_before:
        _tell_member(db, YOURS_CHANGED, booking, actor, now, before=before, note=note_before)
    if not at_once and stay_text(booking) != before:
        kind = REQUESTED if booking.confirmed_at is None else CHANGED
        _tell_board(db, kind, booking, actor, now, before=before)
    return again and not at_once


def move(
    db: Session,
    actor: User,
    booking: Booking,
    new_places: tuple[Place, ...],
    *,
    now: datetime | None = None,
) -> None:
    """The board puts a booking's people somewhere else, for the same days.

    It stays confirmed or a request, as it was: the board decided the new place.
    Someone else's booking: they are told, with where they slept before.
    """
    now = now or utcnow()
    _check_actor(actor, BOOK_FOR_OTHERS, en.BOOKING_NOT_FOR_OTHERS)
    _still_holds(db, booking, now)
    if booking.arrives_on < today(db, now):
        raise BookingError(en.BOOKING_MOVE_STARTED)
    stay = Stay(booking.arrives_on, booking.leaves_on, new_places, booking.note)
    _check_stay(db, stay, booking.member)
    before = ", ".join(place_name(p) for p in booking.places)

    def apply() -> None:
        booking.places = _place_rows(stay)

    _write(db, booking, stay, apply)
    if booking.user_id is not None and booking.user_id != actor.id:
        outbox.queue(
            db,
            MOVED,
            user=booking.user_id,
            subject=("booking", booking.id),
            details={"before": before, "by": actor.id},
            now=now,
        )


def confirm(db: Session, actor: User, booking: Booking, *, now: datetime | None = None) -> None:
    now = now or utcnow()
    _check_actor(actor, CONFIRM_BOOKINGS, en.BOOKING_NOT_CONFIRMER)
    _still_holds(db, booking, now)
    if booking.confirmed_at is not None:
        raise BookingError(en.BOOKING_ALREADY_CONFIRMED)
    booking.confirmed_at = now
    booking.confirmed_by = actor.id
    db.flush()
    _tell_decided(db, booking, actor, CONFIRMED, now)


def decline(
    db: Session, actor: User, booking: Booking, reason: str, *, now: datetime | None = None
) -> None:
    """Say no to a request, with a reason the member reads. Frees its places."""
    now = now or utcnow()
    _check_actor(actor, CONFIRM_BOOKINGS, en.BOOKING_NOT_CONFIRMER)
    _still_holds(db, booking, now)
    if booking.confirmed_at is not None:
        raise BookingError(en.BOOKING_ALREADY_CONFIRMED)
    reason = _text(reason, REASON_MAX)
    if not reason:
        raise BookingError(en.BOOKING_NEEDS_REASON)
    booking.declined_at = now
    booking.declined_by = actor.id
    booking.decline_reason = reason
    db.flush()
    _tell_decided(db, booking, actor, DECLINED, now)


def cancel(db: Session, actor: User, booking: Booking, *, now: datetime | None = None) -> None:
    """Cancel a booking that isn't over yet. Frees its places."""
    now = now or utcnow()
    _may_change(actor, booking)
    _still_holds(db, booking, now)
    booking.cancelled_at = now
    booking.cancelled_by = actor.id
    db.flush()
    _tell_member(db, YOURS_CANCELLED, booking, actor, now, before=stay_text(booking))
    if not actor.may(CONFIRM_BOOKINGS):
        _tell_board(db, CANCELLED, booking, actor, now, before=stay_text(booking))


# --- arriving and leaving ----------------------------------------------------------


def arrived_on(db: Session, booking: Booking) -> date:
    """The first day of the stay: the day they said they arrived, or the planned one."""
    if booking.arrived_at is None:
        return booking.arrives_on
    return booking.arrived_at.astimezone(community.timezone(db)).date()


def _when(db: Session, day: date, now: datetime) -> datetime:
    """The moment written down for `day`: now if it is today, else midday then."""
    if day == today(db, now):
        return now
    return datetime.combine(day, time(12), community.timezone(db)).astimezone(UTC)


def _may_say(actor: User, booking: Booking) -> None:
    _may_change(actor, booking)
    if booking.cancelled_at is not None:
        raise BookingError(en.BOOKING_CANCELLED)
    if booking.declined_at is not None:
        raise BookingError(en.BOOKING_DECLINED)


def arrive(
    db: Session, actor: User, booking: Booking, day: date, *, now: datetime | None = None
) -> None:
    """Write down the day the member arrived. Coming later than planned is fine;
    coming earlier needs a free place, so it is a change of the stay."""
    now = now or utcnow()
    _may_say(actor, booking)
    if day < booking.arrives_on:
        raise BookingError(en.BOOKING_ARRIVING_EARLIER.format(day=booking.arrives_on))
    left = None if booking.left_at is None else booking.left_at.astimezone(community.timezone(db))
    if day >= booking.leaves_on or (left is not None and day > left.date()):
        raise BookingError(en.BOOKING_ARRIVING_AFTER)
    if day > today(db, now):
        raise BookingError(en.BOOKING_NOT_YET)
    booking.arrived_at = _when(db, day, now)
    db.flush()


def leave(
    db: Session, actor: User, booking: Booking, day: date, *, now: datetime | None = None
) -> None:
    """Write down the day the member left. Leaving earlier than planned is fine and
    frees the nights after; staying longer needs a free place, so it is a change. A
    stay is at least one night: not staying at all is cancelling it."""
    now = now or utcnow()
    _may_say(actor, booking)
    if day > booking.leaves_on:
        raise BookingError(en.BOOKING_STAYING_LONGER.format(day=booking.leaves_on))
    if day <= arrived_on(db, booking):
        raise BookingError(en.BOOKING_LEAVING_BEFORE.format(day=arrived_on(db, booking)))
    if day > today(db, now):
        raise BookingError(en.BOOKING_NOT_YET)
    booking.left_at = _when(db, day, now)
    db.flush()


# --- keeping names only as long as needed ------------------------------------------


def remove_old_names(db: Session, now: datetime | None = None) -> int:
    """Remove who stayed, notes and reasons from bookings that ended long enough ago.

    The days, the people and the places stay, for the forecast. A member's own
    tent or van would still say whose it was, so only its space stays. Returns how
    many bookings lost their names.
    """
    now = now or utcnow()
    before = today(db, now) - timedelta(days=settings(db).names_kept_days)
    old = select(Booking.id).where(Booking.leaves_on < before, Booking.names_removed_at.is_(None))
    ids = list(db.scalars(old))
    if not ids:
        return 0
    own_tents = select(Tent.id).where(Tent.owner_id.is_not(None))
    db.execute(
        update(BookingPlace)
        .where(BookingPlace.booking_id.in_(ids))
        .where(or_(BookingPlace.van_id.is_not(None), BookingPlace.tent_id.in_(own_tents)))
        .values(van_id=None, tent_id=None)
    )
    db.execute(
        update(Booking)
        .where(Booking.id.in_(ids))
        .values(
            user_id=None,
            note=None,
            decline_reason=None,
            created_by=None,
            confirmed_by=None,
            declined_by=None,
            cancelled_by=None,
            names_removed_at=now,
        )
    )
    db.expire_all()
    return len(ids)
