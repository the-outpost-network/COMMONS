"""The checklists for arriving and leaving: the one place their rules live.

The community writes the points on the settings page (app/bookings/admin_checklists.py).
A member sees the points that apply to their stay, on the web and in chat, and ticks
them off for that stay. Only they see what they ticked: nobody is checked up on.

A point limited to the last person who leaves applies only to someone COMMONS asked
first. When nobody is booked for the night after a stay, people can still be there
without a booking, so the leaving checklist asks the member whether anyone else is
still on the property; the points for the last person are theirs once they answer
that nobody is (`say_who_stays`). Until then the question stands in their place.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete as sql_delete
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.base.models import Space, User, utcnow
from app.bookings import bookings
from app.bookings.models import (
    CHECKLIST_POINT_MAX,
    CHECKLISTS,
    PLACE_KINDS,
    Booking,
    BookingPlace,
    ChecklistPoint,
    ChecklistTick,
)
from app.i18n import en

# How a point is limited, as one form value: "", "last", "space:<id>" or "kind:<kind>".
LAST = "last"
SPACE_PREFIX = "space:"
KIND_PREFIX = "kind:"


class ChecklistError(ValueError):
    """A change the rules refuse; `field` names the form field it is about."""

    def __init__(self, message: str, field: str | None = None):
        super().__init__(message)
        self.field = field


class PointSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    checklist: Annotated[str, Field(pattern="^(" + "|".join(CHECKLISTS) + ")$")]
    text: Annotated[str, Field(min_length=1, max_length=CHECKLIST_POINT_MAX)]
    only: str = ""


@dataclass(frozen=True)
class Point:
    """A point as one member sees it for one stay."""

    point: ChecklistPoint
    number: int
    ticked: bool

    @property
    def id(self) -> int:
        return self.point.id

    @property
    def text(self) -> str:
        return self.point.text


def points(db: Session, checklist: str | None = None) -> list[ChecklistPoint]:
    """The points in their order, of one checklist or of both."""
    query = select(ChecklistPoint).order_by(
        ChecklistPoint.checklist, ChecklistPoint.position, ChecklistPoint.id
    )
    if checklist is not None:
        query = query.where(ChecklistPoint.checklist == checklist)
    return list(db.scalars(query))


def get(db: Session, point_id: int) -> ChecklistPoint | None:
    return db.get(ChecklistPoint, point_id)


def only_of(point: ChecklistPoint) -> str:
    """How a point is limited, as the form gives it."""
    if point.only_last_to_leave:
        return LAST
    if point.only_space_id is not None:
        return f"{SPACE_PREFIX}{point.only_space_id}"
    if point.only_place_kind is not None:
        return f"{KIND_PREFIX}{point.only_place_kind}"
    return ""


def only_text(point: ChecklistPoint) -> str:
    """Who a point is for, in a few words; empty for everyone."""
    if point.only_last_to_leave:
        return en.CHECKLIST_ONLY_LAST
    if point.only_space is not None:
        return en.CHECKLIST_ONLY_SPACE.format(space=point.only_space.name)
    if point.only_place_kind is not None:
        return en.CHECKLIST_ONLY_KIND[point.only_place_kind]
    return ""


def values(point: ChecklistPoint) -> dict[str, Any]:
    """What the decision log records of a point."""
    return {
        "checklist": point.checklist,
        "text": point.text,
        "position": point.position,
        "only": only_of(point),
    }


def _limit(db: Session, only: str) -> tuple[int | None, str | None, bool]:
    if not only:
        return None, None, False
    if only == LAST:
        return None, None, True
    if only.startswith(KIND_PREFIX) and only.removeprefix(KIND_PREFIX) in PLACE_KINDS:
        return None, only.removeprefix(KIND_PREFIX), False
    if only.startswith(SPACE_PREFIX) and only.removeprefix(SPACE_PREFIX).isdigit():
        space = db.get(Space, int(only.removeprefix(SPACE_PREFIX)))
        if space is not None:
            return space.id, None, False
    raise ChecklistError(en.CHECKLIST_BAD_ONLY, "only")


def _write(db: Session, point: ChecklistPoint, spec: PointSpec) -> None:
    point.only_space_id, point.only_place_kind, point.only_last_to_leave = _limit(db, spec.only)
    point.text = spec.text


def create(db: Session, spec: PointSpec) -> ChecklistPoint:
    """A new point, at the end of its checklist."""
    last = db.scalar(
        select(func.max(ChecklistPoint.position)).where(ChecklistPoint.checklist == spec.checklist)
    )
    point = ChecklistPoint(checklist=spec.checklist, position=(last or 0) + 1)
    _write(db, point, spec)
    db.add(point)
    db.flush()
    return point


def update(db: Session, point: ChecklistPoint, spec: PointSpec) -> None:
    """Change a point's words or who it is for; it stays in its checklist and place."""
    _write(db, point, spec)
    db.flush()


def move(db: Session, point: ChecklistPoint, up: bool) -> bool:
    """Swap the point with the one before or after it; False at either end."""
    siblings = points(db, point.checklist)
    i = next(n for n, p in enumerate(siblings) if p.id == point.id)
    j = i - 1 if up else i + 1
    if not 0 <= j < len(siblings):
        return False
    for position, p in enumerate(siblings, start=1):
        p.position = position
    siblings[i].position, siblings[j].position = siblings[j].position, siblings[i].position
    db.flush()
    return True


def delete(db: Session, point: ChecklistPoint) -> None:
    """Remove a point, and with it what members ticked of it."""
    db.execute(sql_delete(ChecklistTick).where(ChecklistTick.point_id == point.id))
    db.delete(point)
    db.flush()


# --- one member's stay -------------------------------------------------------------


def _sleeps_in(place: BookingPlace, kind: str) -> bool:
    if kind == "bed":
        return place.bed_id is not None
    if kind == "own_van":
        return place.van_id is not None
    if place.tent is None:
        return False
    return (place.tent.owner_id is None) == (kind == "our_tent")


def _applies(point: ChecklistPoint, booking: Booking, last: bool) -> bool:
    if point.only_last_to_leave:
        return last
    if point.only_space_id is not None:
        return any(
            (p.space_of is not None and p.space_of.id == point.only_space_id)
            for p in booking.places
        )
    if point.only_place_kind is not None:
        return any(_sleeps_in(p, point.only_place_kind) for p in booking.places)
    return True


def is_last_to_leave(db: Session, booking: Booking) -> bool:
    """Nobody else is booked for the night after this stay, as far as COMMONS knows."""
    night: date = booking.leaves_on
    staying = db.scalar(
        select(func.count(Booking.id)).where(
            Booking.id != booking.id,
            Booking.cancelled_at.is_(None),
            Booking.declined_at.is_(None),
            Booking.left_at.is_(None),
            Booking.arrives_on <= night,
            Booking.leaves_on > night,
        )
    )
    return not staying


def _has_last_points(db: Session) -> bool:
    return any(p.only_last_to_leave for p in points(db, "leaving"))


def asks_who_stays(db: Session, booking: Booking) -> bool:
    """Whether the leaving checklist asks if anyone else is still on the property:
    the community has points for the last person, nobody is booked after this stay,
    and the member hasn't said yet."""
    return (
        booking.someone_stays_on is None and _has_last_points(db) and is_last_to_leave(db, booking)
    )


def is_the_last(db: Session, booking: Booking) -> bool:
    """Nobody is booked after this stay, and the member said nobody else is there."""
    return booking.someone_stays_on is False and is_last_to_leave(db, booking)


def say_who_stays(db: Session, member: User, booking: Booking, *, someone_stays: bool | None):
    """The member's answer whether anyone else is still there when they leave; None
    takes it back (caller commits)."""
    if booking.user_id != member.id:
        raise bookings.NotAllowed(en.BOOKING_ONLY_YOURS)
    booking.someone_stays_on = someone_stays
    db.flush()


def for_stay(db: Session, booking: Booking, checklist: str) -> list[Point]:
    """The points of a checklist that apply to this stay, numbered, with what is ticked."""
    last = checklist == "leaving" and is_the_last(db, booking)
    ticked = set(
        db.scalars(select(ChecklistTick.point_id).where(ChecklistTick.booking_id == booking.id))
    )
    found = [p for p in points(db, checklist) if _applies(p, booking, last)]
    return [Point(p, n, p.id in ticked) for n, p in enumerate(found, start=1)]


def tick(
    db: Session, member: User, booking: Booking, point_ids: list[int], *, undo: bool = False
) -> None:
    """Tick points of the member's own stay off, or untick them (caller commits)."""
    if booking.user_id != member.id:
        raise bookings.NotAllowed(en.BOOKING_ONLY_YOURS)
    if undo:
        db.execute(
            sql_delete(ChecklistTick).where(
                ChecklistTick.booking_id == booking.id, ChecklistTick.point_id.in_(point_ids)
            )
        )
        db.flush()
        return
    done = set(
        db.scalars(select(ChecklistTick.point_id).where(ChecklistTick.booking_id == booking.id))
    )
    for point_id in point_ids:
        if point_id not in done:
            db.add(ChecklistTick(booking_id=booking.id, point_id=point_id, ticked_at=utcnow()))
    db.flush()


def text_for_stay(db: Session, booking: Booking, checklist: str) -> str:
    """The checklist for this stay as the chat shows it: numbered, ticked or not."""
    found = for_stay(db, booking, checklist)
    asking = checklist == "leaving" and asks_who_stays(db, booking)
    if not found and not asking:
        return en.CHECKLIST_EMPTY[checklist]
    lines = []
    for p in found:
        line = en.CHECKLIST_LINE_DONE if p.ticked else en.CHECKLIST_LINE
        lines.append(line.format(number=p.number, text=p.text))
        if p.point.only_last_to_leave:
            lines.append(en.CHECKLIST_LAST_SAID)
    if asking:
        lines.append(en.CHECKLIST_ASK_WHO_STAYS)
    elif checklist == "leaving" and booking.someone_stays_on and _has_last_points(db):
        lines.append(en.CHECKLIST_SOMEONE_STAYS)
    return en.CHECKLIST_HEAD[checklist] + "\n" + "\n".join(lines)


def export(db: Session, member: User) -> list[dict[str, Any]]:
    """What the member ticked off, for their data download."""
    rows = db.execute(
        select(ChecklistTick, ChecklistPoint, Booking)
        .join(ChecklistPoint, ChecklistPoint.id == ChecklistTick.point_id)
        .join(Booking, Booking.id == ChecklistTick.booking_id)
        .where(Booking.user_id == member.id)
        .order_by(ChecklistTick.ticked_at)
    )
    return [
        {
            "booking": b.id,
            "checklist": p.checklist,
            "point": p.text,
            "ticked_at": t.ticked_at.isoformat(),
        }
        for t, p, b in rows
    ]
