"""Bookings' tables: the places to sleep.

A bed is fixed in a space. A tent without an owner is one of the community's; with
an owner it was brought by that member. A van is always brought by a member. Tents
and vans stand on a space with room: a tent takes `spots_needed` of its camping
spots, a van one of its parking spots. Archived, never deleted once anything refers
to them.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.base.models import Base, Space, UTCDateTime

# Most people one bed, tent or van sleeps, and most spots one tent takes.
MOST_PEOPLE = 20
MOST_SPOTS = 10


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
