"""Resources' tables: categories, their chat words and the ledger."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.base.models import Base, Member, UTCDateTime, utcnow

KINDS = ("stock", "flow")


class ResourceCategory(Base):
    """Something the community keeps track of, e.g. water (l) or firewood (m³).

    Seeded once from community.yaml, then managed by admins. The level is never
    stored here: it is derived from the ledger entries (D2). Categories with
    history are archived, never deleted (the database refuses the delete as
    soon as an entry points at them).
    """

    __tablename__ = "resource_category"
    __table_args__ = (
        CheckConstraint("kind IN ('stock', 'flow')", name="ck_resource_category_kind"),
        CheckConstraint(
            "shortage_threshold IS NULL OR shortage_threshold >= 0",
            name="ck_resource_category_threshold",
        ),
        CheckConstraint("capacity IS NULL OR capacity > 0", name="ck_resource_category_capacity"),
        CheckConstraint(
            "forecast_horizon_days BETWEEN 1 AND 365", name="ck_resource_category_horizon"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Fixed id used by chat and code ("water"); never changes after creation.
    slug: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(60))
    unit: Mapped[str] = mapped_column(String(20))
    # stock: a level that is read and topped up; flow: only use and add events.
    kind: Mapped[str] = mapped_column(String(10))
    # Below this level the community is warned (D7). NULL = no warning.
    shortage_threshold: Mapped[float | None] = mapped_column(Float)
    # Full tank / full woodshed, for the level bar. NULL = unknown.
    capacity: Mapped[float | None] = mapped_column(Float)
    forecast_horizon_days: Mapped[int] = mapped_column(Integer, default=30)
    # Display order on the board and in settings (lower first).
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    aliases: Mapped[list[ResourceAlias]] = relationship(
        back_populates="category",
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="ResourceAlias.alias",
    )

    @property
    def is_active(self) -> bool:
        return self.archived_at is None

    @property
    def alias_names(self) -> list[str]:
        return [a.alias for a in self.aliases]


class ResourceAlias(Base):
    """Another word members use in chat for a category ("wood" -> firewood).

    Stored normalized (lower case, single spaces); the primary key makes an
    alias unique across all categories.
    """

    __tablename__ = "resource_alias"

    alias: Mapped[str] = mapped_column(String(40), primary_key=True)
    category_id: Mapped[int] = mapped_column(
        ForeignKey("resource_category.id", ondelete="CASCADE"), index=True
    )

    category: Mapped[ResourceCategory] = relationship(back_populates="aliases")


ENTRY_TYPES = ("reading", "use", "add", "correction")
ENTRY_CHANNELS = ("web", "matrix", "sensor")
EDIT_WINDOW_MINUTES = 15

# The database itself refuses to rewrite history: no DELETE at all, and UPDATE
# only inside the edit window (EDIT_WINDOW_MINUTES). The trigger is created by
# migration 0002_resources (resource_entry_guard) and extended in 0003_entry_void.


class ResourceEntry(Base):
    """One thing a member logged: a reading, a use, a refill, or a correction.

    Never deleted. The author may edit it for 15 minutes; after that only a
    `correction` row pointing at the original changes what it counts for. Both
    rules are also enforced by a PostgreSQL trigger (see below), so no code path
    can rewrite history. A `void` correction undoes an entry: it no longer counts.
    Levels are derived from these rows (app/resources/ledger.py).
    """

    __tablename__ = "resource_entry"
    __table_args__ = (
        CheckConstraint(
            "entry_type IN ('reading', 'use', 'add', 'correction')",
            name="ck_resource_entry_type",
        ),
        CheckConstraint("channel IN ('web', 'matrix', 'sensor')", name="ck_resource_entry_channel"),
        CheckConstraint("amount >= 0", name="ck_resource_entry_amount"),
        # A correction always points at the entry it fixes; nothing else does.
        CheckConstraint(
            "(entry_type = 'correction') = (corrects_id IS NOT NULL)",
            name="ck_resource_entry_corrects",
        ),
        # Only a correction can say "this entry didn't happen" (undo).
        CheckConstraint("NOT void OR entry_type = 'correction'", name="ck_resource_entry_void"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("resource_category.id"), index=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("member.id"), index=True)
    channel: Mapped[str] = mapped_column(String(10))
    entry_type: Mapped[str] = mapped_column(String(12))
    amount: Mapped[float] = mapped_column(Float)
    note: Mapped[str | None] = mapped_column(String(140))
    # When it happened (members may log a reading from this morning).
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    # When it was written; the edit window counts from here.
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    edited_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    corrects_id: Mapped[int | None] = mapped_column(ForeignKey("resource_entry.id"), index=True)
    # On a correction: the entry it points at no longer counts at all (undo).
    void: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    category: Mapped[ResourceCategory] = relationship(lazy="joined")
    member: Mapped[Member] = relationship(lazy="joined")
    corrects: Mapped[ResourceEntry | None] = relationship(remote_side=[id], lazy="joined")
