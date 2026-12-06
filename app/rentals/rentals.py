"""Rentals of rentable things (theatre, car, saw).

The web calendar and chat call these functions, with the same checks, as the
member who rents. Callers commit; events go out after the commit
(`app.base.events`), and the COMMONS room gets a line for each (`app.notifications.feed`).

Think of a library. A member rents a thing now or for later; the end is
optional and only a hint, because COMMONS can't make anyone give a thing back,
it reminds them instead. A rental without an end blocks the thing for the
community's open-rental window (2 hours by default) from its start; after
that the rental stays open, but others can rent the thing, and the event
says who still has it so COMMONS can tell them it is needed.

Overlaps are rejected by the database (`ex_rental_overlap` on
[starts_at, blocks_until)), also when two members rent at the same moment: one
gets the rental, the other a `Conflict` naming who has it.

COMMONS informs, people decide: a late return is never extended or decided
automatically. A vehicle or tool whose end has passed counts as still with the
member (`who_has`) until they give it back; a space is free again at its end.

Members change, extend, shorten, give back and cancel their own rentals;
admins can change and cancel anyone's, which goes into the decision log.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.base import decision_log
from app.base.community import timezone
from app.base.events import Event, publish
from app.base.members import member_name
from app.base.models import User, utcnow
from app.base.textfmt import when_range
from app.i18n import en
from app.rentals import rentables
from app.rentals.models import OVERLAP_CONSTRAINT, RENTAL_CHANNELS, Rentable, Rental
from app.rentals.permissions import CHANGE_OTHERS_RENTALS, RENT

MAX_AHEAD = timedelta(days=2 * 366)
# "Now" in a chat message is a little in the past by the time it is rented.
START_GRACE = timedelta(minutes=15)
NOTE_MAX = 200
DESTINATION_MAX = 100
REASON_MAX = 200
_UNSET: object = object()


class RentalError(ValueError):
    """A rule was broken; the message can be shown to the member."""


class NotAllowed(RentalError):
    pass


class Conflict(RentalError):
    """The thing is already rented then; `blocking` are the rentals in the way."""

    def __init__(self, message: str, blocking: list[Rental]) -> None:
        super().__init__(message)
        self.blocking = blocking


@dataclass
class Availability:
    """The rentals that block a time window, and who has the thing when it starts."""

    rentals: list[Rental] = field(default_factory=list)
    holders: list[Rental] = field(default_factory=list)

    @property
    def free(self) -> bool:
        return not self.rentals


# --- checks --------------------------------------------------------------------


def _check_member(member: User) -> None:
    if not member.is_active:
        raise NotAllowed(en.RENTAL_DEACTIVATED)
    if not member.may(RENT):
        raise NotAllowed(en.RENTAL_NOT_ALLOWED)


def _check_channel(channel: str) -> None:
    if channel not in RENTAL_CHANNELS:
        raise RentalError(en.RENTAL_UNKNOWN_CHANNEL)


def _check_thing(thing: Rentable) -> None:
    if not thing.is_active:
        raise RentalError(en.RENTAL_ARCHIVED.format(name=thing.name))


def _aware(*times: datetime | None) -> None:
    for t in times:
        if t is not None and t.tzinfo is None:
            raise RentalError(en.RENTAL_NO_TIMEZONE)


def _text(value: str | None, limit: int, what: str) -> str | None:
    if value is None:
        return None
    if any(ord(ch) < 32 and ch not in "\t\n\r" for ch in value):
        raise RentalError(en.RENTAL_ONE_LINE.format(what=what))
    value = " ".join(value.split())
    if len(value) > limit:
        raise RentalError(en.RENTAL_TEXT_TOO_LONG.format(what=what, max=limit))
    return value or None


def _destination(thing: Rentable, value: str | None) -> str | None:
    value = _text(value, DESTINATION_MAX, "destination")
    if value is not None and thing.type != "vehicle":
        raise RentalError(en.RENTAL_DESTINATION_VEHICLES)
    return value


def _check_times(
    starts_at: datetime, ends_at: datetime | None, now: datetime, *, check_start: bool = True
) -> None:
    _aware(starts_at, ends_at)
    if check_start and starts_at < now - START_GRACE:
        raise RentalError(en.RENTAL_IN_THE_PAST)
    if starts_at > now + MAX_AHEAD:
        raise RentalError(en.RENTAL_TOO_FAR)
    if ends_at is not None:
        if ends_at <= starts_at:
            raise RentalError(en.RENTAL_END_BEFORE_START)
        if ends_at <= now:
            raise RentalError(en.RENTAL_END_IN_THE_PAST)


def _blocks_until(db: Session, starts_at: datetime, ends_at: datetime | None) -> datetime:
    if ends_at is not None:
        return ends_at
    return starts_at + timedelta(hours=rentables.settings(db).open_rental_hours)


def _still_open(rental: Rental) -> None:
    if rental.cancelled_at is not None:
        raise RentalError(en.RENTAL_CANCELLED)
    if rental.returned_at is not None:
        raise RentalError(en.RENTAL_RETURNED)


def _is_admin(member: User) -> bool:
    """May change, return or cancel anyone's rental (admins, unless the community changed that)."""
    return member.may(CHANGE_OTHERS_RENTALS)


def _own(rental: Rental, member: User) -> None:
    _check_member(member)
    if rental.user_id != member.id:
        raise NotAllowed(en.RENTAL_ONLY_YOURS)


_tz = timezone


# --- reading -------------------------------------------------------------------


def _active(thing: Rentable):
    return select(Rental).where(Rental.rentable_id == thing.id, Rental.cancelled_at.is_(None))


def overlapping(
    db: Session, thing: Rentable, starts_at: datetime, ends_at: datetime
) -> list[Rental]:
    """Active rentals of `thing` that block some of [starts_at, ends_at)."""
    q = _active(thing).where(Rental.blocks_until > starts_at, Rental.starts_at < ends_at)
    return list(db.scalars(q.order_by(Rental.starts_at, Rental.id)))


def who_has(db: Session, thing: Rentable, at: datetime | None = None) -> list[Rental]:
    """Who has `thing` at `at`: started, not given back, and not over.

    A rental without an end lasts until it is given back. A vehicle or tool
    past its end is still with the member until they give it back; a space is
    free again at its end. Usually one rental or none; two when someone still
    has it and the next rental has started, and both should hear about it.
    """
    at = at or utcnow()
    q = _active(thing).where(Rental.starts_at <= at, Rental.returned_at.is_(None))
    if thing.type == "space":
        q = q.where(or_(Rental.ends_at.is_(None), Rental.ends_at > at))
    return list(db.scalars(q.order_by(Rental.starts_at, Rental.id)))


def availability(
    db: Session, thing: Rentable, starts_at: datetime, ends_at: datetime | None = None
) -> Availability:
    """Can `thing` be rented from `starts_at` (until `ends_at`, or with no end)?"""
    _aware(starts_at, ends_at)
    if ends_at is not None and ends_at <= starts_at:
        raise RentalError(en.RENTAL_END_BEFORE_START)
    blocks = _blocks_until(db, starts_at, ends_at)
    return Availability(
        rentals=overlapping(db, thing, starts_at, blocks),
        holders=who_has(db, thing, starts_at),
    )


def next_rental(db: Session, thing: Rentable, after: datetime) -> Rental | None:
    """The first active rental of `thing` that starts after `after`."""
    return db.scalars(
        _active(thing).where(Rental.starts_at > after).order_by(Rental.starts_at).limit(1)
    ).first()


def get(db: Session, rental_id: int) -> Rental | None:
    return db.get(Rental, rental_id)


def day_range(first: date, last: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """Whole days, both included, in the community's time zone, as UTC.

    01.12.26 to 13.12.26 = from midnight on 1 Dec to midnight at the end of 13 Dec.
    """
    if last < first:
        raise RentalError(en.RENTAL_LAST_BEFORE_FIRST)
    start = datetime.combine(first, time(0), tz)
    end = datetime.combine(last + timedelta(days=1), time(0), tz)
    return start.astimezone(UTC), end.astimezone(UTC)


# --- writing -------------------------------------------------------------------


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.astimezone(UTC).isoformat()


def _event(kind: str, rental: Rental, **extra) -> Event:
    return Event(
        kind,
        {
            "rental_id": rental.id,
            "rentable_id": rental.rentable_id,
            "member_id": rental.user_id,
            "starts_at": _iso(rental.starts_at),
            "ends_at": _iso(rental.ends_at),
            "channel": rental.channel,
            **extra,
        },
    )


def _conflict(db: Session, thing: Rentable, starts_at: datetime, blocks_until: datetime, own_id):
    with db.no_autoflush:  # the refused change must not be written again by the query
        blocking = [b for b in overlapping(db, thing, starts_at, blocks_until) if b.id != own_id]
    first = blocking[0] if blocking else None
    if first is not None and first.ends_at is None:
        since = when_range(first.starts_at, None, _tz(db)).removeprefix("from ")
        message = en.RENTAL_WITH.format(name=thing.name, who=member_name(first.member), since=since)
    else:
        message = en.RENTAL_CONFLICT.format(name=thing.name)
    return Conflict(message, blocking)


def _write(db: Session, rental: Rental, apply, starts_at, blocks_until) -> None:
    """Apply and write a rental in a savepoint; the exclusion constraint decides overlaps.

    `apply` makes the change inside the savepoint: `begin_nested` writes pending
    changes before it starts, so a change made earlier would not be undone.
    """
    try:
        with db.begin_nested():
            apply()
            db.flush()
    except IntegrityError as e:
        if getattr(getattr(e.orig, "diag", None), "constraint_name", None) != OVERLAP_CONSTRAINT:
            raise
        raise _conflict(db, rental.rentable, starts_at, blocks_until, rental.id) from None


def _still_with(db: Session, rental: Rental, now: datetime) -> list[int]:
    """Who has the thing now with no end, or past their end, so COMMONS can tell them."""
    return [
        b.id
        for b in who_has(db, rental.rentable, now)
        if b.id != rental.id and (b.ends_at is None or b.ends_at <= now)
    ]


def rent(
    db: Session,
    member: User,
    thing: Rentable,
    starts_at: datetime,
    ends_at: datetime | None = None,
    *,
    channel: str,
    note: str | None = None,
    destination: str | None = None,
    now: datetime | None = None,
) -> Rental:
    """Rent `thing` as `member` from `starts_at`, until `ends_at` (a hint) or with no end."""
    now = now or utcnow()
    _check_member(member)
    _check_channel(channel)
    _check_thing(thing)
    _check_times(starts_at, ends_at, now)
    rental = Rental(
        rentable=thing,
        user_id=member.id,
        starts_at=starts_at,
        ends_at=ends_at,
        blocks_until=_blocks_until(db, starts_at, ends_at),
        note=_text(note, NOTE_MAX, "note"),
        destination=_destination(thing, destination),
        channel=channel,
        created_at=now,
    )
    _write(db, rental, lambda: db.add(rental), rental.starts_at, rental.blocks_until)
    following = next_rental(db, thing, rental.starts_at)
    publish(
        db,
        _event(
            "rental.created",
            rental,
            still_with=_still_with(db, rental, now),
            next_rental_id=following.id if following else None,
        ),
    )
    return rental


def _details(rental: Rental) -> dict[str, str | None]:
    return {
        "starts_at": _iso(rental.starts_at),
        "ends_at": _iso(rental.ends_at),
        "note": rental.note,
        "destination": rental.destination,
    }


def change(
    db: Session,
    actor: User,
    rental: Rental,
    *,
    starts_at: datetime | object = _UNSET,
    ends_at: datetime | object | None = _UNSET,
    note: str | object | None = _UNSET,
    destination: str | object | None = _UNSET,
    signer: decision_log.Signer | None = None,
    now: datetime | None = None,
) -> Rental:
    """Change a rental: the member's own, or anyone's by an admin (logged, with `signer`).

    Only what is passed changes. An end can move later too, while nobody else
    has rented that time; `ends_at=None` removes it. A started rental keeps its start.
    """
    now = now or utcnow()
    _check_member(actor)
    by_admin = rental.user_id != actor.id
    if by_admin and not _is_admin(actor):
        raise NotAllowed(en.RENTAL_ONLY_YOURS)
    if by_admin and signer is None:
        raise decision_log.DecisionLogError("an admin change needs the decision-log signer")
    _still_open(rental)
    thing = rental.rentable
    old = _details(rental)

    new_start = rental.starts_at if starts_at is _UNSET else starts_at
    new_end = rental.ends_at if ends_at is _UNSET else ends_at
    started = rental.starts_at <= now
    if started and new_start != rental.starts_at:
        raise RentalError(en.RENTAL_START_FIXED)
    _check_times(new_start, new_end, now, check_start=not started)
    new_note = rental.note if note is _UNSET else _text(note, NOTE_MAX, "note")
    new_destination = (
        rental.destination if destination is _UNSET else _destination(thing, destination)
    )
    if (new_start, new_end, new_note, new_destination) == (
        rental.starts_at,
        rental.ends_at,
        rental.note,
        rental.destination,
    ):
        return rental
    blocks = rental.blocks_until
    if (new_start, new_end) != (rental.starts_at, rental.ends_at):
        blocks = _blocks_until(db, new_start, new_end)

    def apply() -> None:
        rental.starts_at, rental.ends_at, rental.blocks_until = new_start, new_end, blocks
        rental.note, rental.destination = new_note, new_destination
        rental.updated_at, rental.updated_by = now, actor.id

    _write(db, rental, apply, new_start, blocks)
    new = _details(rental)
    if by_admin:
        decision_log.append(
            db,
            signer,
            "rental.changed_by_admin",
            {
                "rental_id": rental.id,
                "rentable": thing.slug,
                "member_id": rental.user_id,
                "old": old,
                "new": new,
            },
            actor=actor.id,
        )
    publish(
        db,
        _event(
            "rental.changed",
            rental,
            by_admin=by_admin,
            changed_by=actor.id,
            old=old,
            still_with=_still_with(db, rental, now),
        ),
    )
    return rental


def return_item(
    db: Session, member: User, rental: Rental, *, now: datetime | None = None
) -> Rental:
    """Give back `member`'s own started rental.

    `returned_at` says when it came back; the end the member gave stays as it
    was (a hint), and the thing is free for others from now on.
    """
    now = now or utcnow()
    _own(rental, member)
    _still_open(rental)
    if rental.starts_at > now:
        raise RentalError(en.RENTAL_NOT_STARTED)
    late = rental.ends_at is not None and rental.ends_at < now
    rental.returned_at = now
    # The end stays what the member said; the thing is free again from now.
    rental.blocks_until = min(
        rental.blocks_until, max(now, rental.starts_at + timedelta(seconds=1))
    )
    db.flush()
    following = next_rental(db, rental.rentable, now)
    publish(
        db,
        _event(
            "rental.returned",
            rental,
            late=late,
            returned_at=_iso(now),
            next_rental_id=following.id if following else None,
        ),
    )
    return rental


def cancel(db: Session, member: User, rental: Rental, *, now: datetime | None = None) -> None:
    """Cancel `member`'s own rental before it starts (after that: give it back)."""
    now = now or utcnow()
    _own(rental, member)
    _still_open(rental)
    if rental.starts_at <= now:
        raise RentalError(en.RENTAL_STARTED)
    rental.cancelled_at = now
    rental.cancelled_by = member.id
    db.flush()
    publish(db, _event("rental.cancelled", rental, by_admin=False))


def admin_cancel(
    db: Session,
    admin: User,
    rental: Rental,
    reason: str,
    signer: decision_log.Signer,
    *,
    now: datetime | None = None,
) -> None:
    """An admin cancels any rental, with a reason; recorded in the decision log."""
    now = now or utcnow()
    _check_member(admin)
    if not _is_admin(admin):
        raise NotAllowed(en.RENTAL_ADMINS_ONLY)
    reason = _text(reason, REASON_MAX, "reason") or ""
    if not reason:
        raise RentalError(en.RENTAL_NEEDS_REASON)
    _still_open(rental)
    rental.cancelled_at = now
    rental.cancelled_by = admin.id
    rental.cancel_reason = reason
    db.flush()
    decision_log.append(
        db,
        signer,
        "rental.cancelled_by_admin",
        {
            "rental_id": rental.id,
            "rentable": rental.rentable.slug,
            "member_id": rental.user_id,
            "starts_at": _iso(rental.starts_at),
            "ends_at": _iso(rental.ends_at),
            "reason": reason,
        },
        actor=admin.id,
    )
    publish(db, _event("rental.cancelled", rental, by_admin=True, reason=reason))
