"""Notifications' tables: the community room feed and the chat outbox."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.base.models import Base, UTCDateTime, utcnow


class EventFeed(Base):
    """What happened, one short line per event, for the COMMONS room (and later the board).

    Written in the same transaction as the change it describes (app/notifications/feed.py), so a
    line exists exactly when the change does. The id is the event-stream id the bot
    resumes from after a reconnect. Summaries are written by code, never by the model.
    """

    __tablename__ = "event_feed"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    kind: Mapped[str] = mapped_column(String(40))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    summary: Mapped[str] = mapped_column(String(500))
    data: Mapped[dict] = mapped_column(JSONB, default=dict)


class ChatNotification(Base):
    """A private message for the Matrix bot to send (outbox, migration 0006): about a
    vote, a welcome to a new member, or the end of a rental (migration 0021)."""

    __tablename__ = "chat_notification"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('opened', 'reminder', 'closed', 'cancelled', 'welcome', 'rental_end')",
            name="ck_chat_notification_kind",
        ),
        CheckConstraint(
            "(kind = 'welcome') = (user_id IS NOT NULL AND proposal_id IS NULL)",
            name="ck_chat_notification_subject",
        ),
        CheckConstraint(
            "(kind = 'rental_end') = (rental_id IS NOT NULL AND proposal_id IS NULL "
            "AND user_id IS NULL)",
            name="ck_chat_notification_rental",
        ),
        Index(
            "uq_chat_notification_rental_end",
            "rental_id",
            unique=True,
            postgresql_where=text("kind = 'rental_end'"),
        ),
        Index(
            "uq_chat_notification_welcome",
            "user_id",
            unique=True,
            postgresql_where=text("kind = 'welcome'"),
        ),
        UniqueConstraint(
            "proposal_id", "kind", "reminder_minute", name="uq_chat_notification_proposal_kind"
        ),
        Index(
            "ix_chat_notification_pending",
            "id",
            postgresql_where=text("delivered_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # A vote message names its vote; a welcome (migration 0016) names the member; the
    # end of a rental names the rental.
    proposal_id: Mapped[int | None] = mapped_column(ForeignKey("proposal.id"))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    rental_id: Mapped[int | None] = mapped_column(ForeignKey("rental.id"))
    kind: Mapped[str] = mapped_column(String(10))
    # Reminders: local time as minutes after midnight (540 = 09:00). 0 for other kinds.
    reminder_minute: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # The model's checked opening line. NULL: not written yet; empty: use the fixed one.
    intro: Mapped[str | None] = mapped_column(String(200))
    # Cancelled votes: the model's clearer wording. The member's words stay on the proposal.
    reworded_reason: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    delivered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
