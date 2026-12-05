"""Rentals' tables: bookable things and their bookings."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.base.models import Base, Member, UTCDateTime, utcnow

# What a bookable thing is; decides what a booking of it asks for (a vehicle: where to).
THING_TYPES = ("space", "vehicle", "tool")
BOOKING_CHANNELS = ("web", "matrix")
OVERLAP_CONSTRAINT = "ex_booking_overlap"


class Bookable(Base):
    """One bookable thing members can book: the theatre, the car, the saw.

    Where it is belongs to the thing, never to a booking. Archived, never
    deleted once it has bookings.
    """

    __tablename__ = "bookable"
    __table_args__ = (
        CheckConstraint("type IN ('space', 'vehicle', 'tool')", name="ck_bookable_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Made from the name when created, then fixed (the decision log refers to it).
    slug: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(60))
    type: Mapped[str] = mapped_column(String(10))
    # Where it is, e.g. "the barn".
    location: Mapped[str | None] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(500), default="")
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    @property
    def is_active(self) -> bool:
        return self.archived_at is None


class Booking(Base):
    """Who has a bookable thing from when, and (as a hint) until when.

    `ends_at` is optional and only a hint: COMMONS can't make anyone give a
    thing back, it reminds them. It stays what the member said; `returned_at`
    is when the thing really came back. `blocks_until` is the end the overlap
    check uses: `ends_at`, or for a booking without an end its start plus the
    community's open-booking window (2 hours by default); a return moves it to
    the return time if that is earlier, so the rest is free again. The PostgreSQL
    exclusion constraint `ex_booking_overlap` rejects two bookings of one thing
    whose [starts_at, blocks_until) overlap unless one is cancelled, also when
    two members book at the same moment.

    Never deleted. A trigger (migration 0005_bookings) allows changing the
    times, the note and the destination while the booking is neither cancelled
    nor given back, and setting `returned_at` and the cancel fields once.
    """

    __tablename__ = "booking"
    __table_args__ = (
        CheckConstraint("channel IN ('web', 'matrix')", name="ck_booking_channel"),
        CheckConstraint("ends_at IS NULL OR ends_at > starts_at", name="ck_booking_times"),
        CheckConstraint(
            "blocks_until > starts_at AND (ends_at IS NULL OR blocks_until = ends_at "
            "OR returned_at IS NOT NULL)",
            name="ck_booking_blocks",
        ),
        CheckConstraint(
            "(cancelled_at IS NULL) = (cancelled_by IS NULL)", name="ck_booking_cancelled_by"
        ),
        CheckConstraint(
            "cancelled_at IS NULL OR returned_at IS NULL", name="ck_booking_cancel_or_return"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bookable_id: Mapped[int] = mapped_column(ForeignKey("bookable.id"), index=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("member.id"), index=True)
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    blocks_until: Mapped[datetime] = mapped_column(UTCDateTime)
    # "cutting firewood"; shown to everyone, like the booking itself.
    note: Mapped[str | None] = mapped_column(String(200))
    # Vehicles only: where the member is going, so others can ask for a lift or an errand.
    destination: Mapped[str | None] = mapped_column(String(100))
    channel: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("member.id"))
    returned_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("member.id"))
    cancel_reason: Mapped[str | None] = mapped_column(String(200))

    bookable: Mapped[Bookable] = relationship(lazy="joined")
    member: Mapped[Member] = relationship(lazy="joined", foreign_keys=[member_id])

    @property
    def is_active(self) -> bool:
        return self.cancelled_at is None
