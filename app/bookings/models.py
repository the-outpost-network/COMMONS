"""Bookings' tables: the places to sleep, the bookings of them, and the checklists for
arriving and leaving.

A bed is fixed in a space. A tent without an owner is one of the community's; with
an owner it was brought by that member. A van is always brought by a member. Tents
and vans stand on a space with room: a tent takes `spots_needed` of its camping
spots, a van one of its parking spots. Archived, never deleted once anything refers
to them.

A booking is someone's time on the property, from the first night to the day of
leaving, with a place for each of its people (`booking_place`). The rules are in
`app.bookings.bookings`; the database refuses a member's second booking at the same
time (`ex_booking_overlap`).

The checklists are what someone should do when they arrive and before they leave,
written by the community (`checklist_point`). A point can be limited to a space, to
a kind of place, or to the last person who leaves. What a member ticked off belongs to
their stay (`checklist_tick`) and is shown to nobody else.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.base.models import Base, Space, User, UTCDateTime, utcnow

# Most people one bed, tent or van sleeps, and most spots one tent takes.
MOST_PEOPLE = 20
MOST_SPOTS = 10
NOTE_MAX = 200
REASON_MAX = 200
CHECKLIST_POINT_MAX = 300
# The two checklists, and the kinds of place a point can be limited to.
CHECKLISTS = ("arriving", "leaving")
PLACE_KINDS = ("bed", "our_tent", "own_tent", "own_van")
OVERLAP_CONSTRAINT = "ex_booking_overlap"


class Bed(Base):
    __tablename__ = "bed"
    __table_args__ = (
        CheckConstraint(f"capacity BETWEEN 1 AND {MOST_PEOPLE}", name="ck_bed_capacity"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    space_id: Mapped[int] = mapped_column(ForeignKey("space.id"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    capacity: Mapped[int] = mapped_column(Integer)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    space: Mapped[Space] = relationship()

    @property
    def is_active(self) -> bool:
        return self.archived_at is None


class Tent(Base):
    __tablename__ = "tent"
    __table_args__ = (
        CheckConstraint(f"capacity BETWEEN 1 AND {MOST_PEOPLE}", name="ck_tent_capacity"),
        CheckConstraint(f"spots_needed BETWEEN 1 AND {MOST_SPOTS}", name="ck_tent_spots_needed"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("property.id"), index=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    capacity: Mapped[int] = mapped_column(Integer)
    spots_needed: Mapped[int] = mapped_column(Integer, default=1)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    @property
    def is_active(self) -> bool:
        return self.archived_at is None


class Van(Base):
    __tablename__ = "van"
    __table_args__ = (
        CheckConstraint(f"capacity BETWEEN 1 AND {MOST_PEOPLE}", name="ck_van_capacity"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    capacity: Mapped[int] = mapped_column(Integer)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Booking(Base):
    """Someone's time on the property: nights from `arrives_on` up to `leaves_on`.

    A booking is a request until the board confirms it (`confirmed_at`), unless the
    community books without confirmation. A request holds its places. Declining or
    cancelling frees them. `arrived_at` and `left_at` are what really happened.
    `someone_stays_on` is the member's answer to whether anyone else is still on the
    property when they leave (None: not asked or not answered yet).
    It is for a user. When the names are removed (`names_removed_at`), the days,
    the people and the places stay.
    """

    __tablename__ = "booking"
    __table_args__ = (
        CheckConstraint("leaves_on > arrives_on", name="ck_booking_days"),
        CheckConstraint(
            "user_id IS NOT NULL OR names_removed_at IS NOT NULL",
            name="ck_booking_for_whom",
        ),
        CheckConstraint(
            "confirmed_at IS NULL OR declined_at IS NULL", name="ck_booking_confirmed_or_declined"
        ),
        CheckConstraint(
            "declined_at IS NULL OR decline_reason IS NOT NULL OR names_removed_at IS NOT NULL",
            name="ck_booking_decline_reason",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"), index=True)
    arrives_on: Mapped[date] = mapped_column(Date, index=True)
    leaves_on: Mapped[date] = mapped_column(Date, index=True)
    arrived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    left_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    someone_stays_on: Mapped[bool | None] = mapped_column(Boolean)
    note: Mapped[str | None] = mapped_column(String(NOTE_MAX))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    confirmed_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    declined_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    declined_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    decline_reason: Mapped[str | None] = mapped_column(String(REASON_MAX))
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    names_removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    member: Mapped[User | None] = relationship(foreign_keys=[user_id])
    places: Mapped[list[BookingPlace]] = relationship(
        back_populates="booking", cascade="all, delete-orphan", order_by="BookingPlace.id"
    )

    @property
    def holds_places(self) -> bool:
        """A request or a confirmed booking; declined and cancelled ones hold nothing."""
        return self.declined_at is None and self.cancelled_at is None

    @property
    def is_confirmed(self) -> bool:
        return self.holds_places and self.confirmed_at is not None

    @property
    def people(self) -> int:
        return sum(p.people for p in self.places)


class BookingPlace(Base):
    """Where some of a booking's people sleep: a bed, or a tent or a van on a space.

    A space without a tent or van is a member's own tent or van whose booking had
    its names removed: the space and the people stay for the counts.
    """

    __tablename__ = "booking_place"
    __table_args__ = (
        CheckConstraint(f"people BETWEEN 1 AND {MOST_PEOPLE}", name="ck_booking_place_people"),
        CheckConstraint(
            "(bed_id IS NOT NULL AND num_nonnulls(space_id, tent_id, van_id) = 0)"
            " OR (bed_id IS NULL AND space_id IS NOT NULL AND num_nonnulls(tent_id, van_id) <= 1)",
            name="ck_booking_place_where",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("booking.id"), index=True)
    people: Mapped[int] = mapped_column(Integer)
    bed_id: Mapped[int | None] = mapped_column(ForeignKey("bed.id"), index=True)
    space_id: Mapped[int | None] = mapped_column(ForeignKey("space.id"), index=True)
    tent_id: Mapped[int | None] = mapped_column(ForeignKey("tent.id"), index=True)
    van_id: Mapped[int | None] = mapped_column(ForeignKey("van.id"), index=True)
    open_to_share: Mapped[bool] = mapped_column(Boolean, default=False)

    booking: Mapped[Booking] = relationship(back_populates="places")
    bed: Mapped[Bed | None] = relationship()
    space: Mapped[Space | None] = relationship()
    tent: Mapped[Tent | None] = relationship()
    van: Mapped[Van | None] = relationship()

    @property
    def space_of(self) -> Space | None:
        """The space these people sleep in or on."""
        return self.bed.space if self.bed is not None else self.space


class ChecklistPoint(Base):
    """One thing to do on arriving or before leaving, in the community's own words.

    Shown to everyone with a stay, unless it is limited: to those who sleep in or on
    `only_space_id`, to those who sleep in a kind of place (`only_place_kind`, one of
    PLACE_KINDS), or to the last person who leaves (`only_last_to_leave`).
    """

    __tablename__ = "checklist_point"
    __table_args__ = (
        CheckConstraint(
            "checklist IN (" + ", ".join(f"'{c}'" for c in CHECKLISTS) + ")",
            name="ck_checklist_point_checklist",
        ),
        CheckConstraint(
            "only_place_kind IS NULL OR only_place_kind IN ("
            + ", ".join(f"'{k}'" for k in PLACE_KINDS)
            + ")",
            name="ck_checklist_point_place_kind",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    checklist: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(String(CHECKLIST_POINT_MAX))
    position: Mapped[int] = mapped_column(Integer, default=0)
    only_space_id: Mapped[int | None] = mapped_column(ForeignKey("space.id"), index=True)
    only_place_kind: Mapped[str | None] = mapped_column(String(20))
    only_last_to_leave: Mapped[bool] = mapped_column(Boolean, default=False)

    only_space: Mapped[Space | None] = relationship()


class ChecklistTick(Base):
    """A point a member ticked off for one of their stays."""

    __tablename__ = "checklist_tick"
    __table_args__ = (
        UniqueConstraint("booking_id", "point_id", name="uq_checklist_tick_booking_point"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    booking_id: Mapped[int] = mapped_column(
        ForeignKey("booking.id", ondelete="CASCADE"), index=True
    )
    point_id: Mapped[int] = mapped_column(
        ForeignKey("checklist_point.id", ondelete="CASCADE"), index=True
    )
    ticked_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
