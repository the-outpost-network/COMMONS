"""Calendar's tables: private phone-calendar links."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.base.models import Base, Member, UTCDateTime, utcnow


class CalendarToken(Base):
    """A member's secret phone-calendar link (ICS). Only the SHA-256 of the token is stored.

    One active link per member (partial unique index); a new one revokes the old.
    The link stops working when it is revoked or the member is deactivated.
    """

    __tablename__ = "calendar_token"
    __table_args__ = (
        Index(
            "uq_calendar_token_active",
            "member_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("member.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    member: Mapped[Member] = relationship(lazy="joined")
