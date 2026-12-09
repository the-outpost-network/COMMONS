"""Notifications' tables: every message COMMONS sends by itself, and who wants which."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.base.models import Base, User, UTCDateTime, utcnow


class Notification(Base):
    """One message COMMONS sends by itself (migration 0024).

    To one user in their private chat with the bot, or, without a user, to the
    COMMONS room. Written in the same transaction as the change it is about, so it
    exists exactly when the change does and a restart of the bot loses none.
    `subject_kind` and `subject_id` say what it is about (a vote, a rental, a ledger
    entry). COMMONS' agent writes the text when it goes out, from the facts; `details`
    keeps the facts of a room post as they were at the change, and the text once
    written. It goes out at `send_at`, after the community's quiet hours; `sent_at`
    says it went.
    `chat_message_id` is the chat message that shows it, where a reply or a tap
    has to find it again (a vote).
    """

    __tablename__ = "notification"
    __table_args__ = (
        Index("ix_notification_due", "send_at", postgresql_where=text("sent_at IS NULL")),
        Index("ix_notification_subject", "subject_kind", "subject_id"),
        Index("ix_notification_chat_message", "chat_message_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    subject_kind: Mapped[str | None] = mapped_column(String(30))
    subject_id: Mapped[int | None] = mapped_column(Integer)
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    send_at: Mapped[datetime] = mapped_column(UTCDateTime)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    chat_message_id: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    user: Mapped[User | None] = relationship()

    @property
    def to_room(self) -> bool:
        return self.user_id is None


class NotificationPreference(Base):
    """One user's choice for one kind of message on one channel. Without a row: on."""

    __tablename__ = "notification_preference"

    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), primary_key=True)
    notification_kind: Mapped[str] = mapped_column(String(40), primary_key=True)
    channel: Mapped[str] = mapped_column(String(10), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)
