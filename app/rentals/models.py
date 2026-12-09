"""Rentals' tables: rentable things and their rentals."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.base.models import Base, User, UTCDateTime, utcnow

# What a rentable thing is; decides what a rental of it asks for (a vehicle: where to).
# Spaces were rented once; those things are archived and keep their rentals.
THING_TYPES = ("vehicle", "tool")
RENTAL_CHANNELS = ("web", "matrix")
OVERLAP_CONSTRAINT = "ex_rental_overlap"


class Rentable(Base):
    """One rentable thing members can rent: the car, the saw.

    Where it is belongs to the thing, never to a rental. Archived, never
    deleted once it has rentals.
    """

    __tablename__ = "rentable"
    __table_args__ = (
        CheckConstraint(
            "type IN ('vehicle', 'tool') OR (type = 'space' AND archived_at IS NOT NULL)",
            name="ck_rentable_type",
        ),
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


class Rental(Base):
    """Who has a rentable thing from when until when.

    A rental ends at its end. `ends_at` is the end the member gave, or for a
    rental without one its start plus the community's rental length (2 hours
    by default); only rentals made before that rule can have none. `returned_at`
    is when the member gave the thing back before its end. `blocks_until` is
    when the rental really ends: `ends_at`, or the moment it was given back,
    or for an old rental without an end its start plus the rental length. Every
    list of what is out and the calendar use it. The PostgreSQL exclusion
    constraint `ex_rental_overlap` rejects two rentals of one thing whose
    [starts_at, blocks_until) overlap unless one is cancelled, also when two
    members rent at the same moment.

    Never deleted. A trigger (migration 0005_rentals) allows changing the
    times, the note and the destination while the rental is neither cancelled
    nor given back, and setting `returned_at` and the cancel fields once.
    """

    __tablename__ = "rental"
    __table_args__ = (
        CheckConstraint("channel IN ('web', 'matrix')", name="ck_rental_channel"),
        CheckConstraint("ends_at IS NULL OR ends_at > starts_at", name="ck_rental_times"),
        CheckConstraint(
            "blocks_until > starts_at AND (ends_at IS NULL OR blocks_until = ends_at "
            "OR returned_at IS NOT NULL)",
            name="ck_rental_blocks",
        ),
        CheckConstraint(
            "(cancelled_at IS NULL) = (cancelled_by IS NULL)", name="ck_rental_cancelled_by"
        ),
        CheckConstraint(
            "cancelled_at IS NULL OR returned_at IS NULL", name="ck_rental_cancel_or_return"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rentable_id: Mapped[int] = mapped_column(ForeignKey("rentable.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    blocks_until: Mapped[datetime] = mapped_column(UTCDateTime)
    # "cutting firewood"; shown to everyone, like the rental itself.
    note: Mapped[str | None] = mapped_column(String(200))
    # Vehicles only: where the member is going, so others can ask for a lift or an errand.
    destination: Mapped[str | None] = mapped_column(String(100))
    channel: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    returned_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    cancel_reason: Mapped[str | None] = mapped_column(String(200))

    rentable: Mapped[Rentable] = relationship(lazy="joined")
    member: Mapped[User] = relationship(lazy="joined", foreign_keys=[user_id])

    @property
    def is_active(self) -> bool:
        return self.cancelled_at is None
