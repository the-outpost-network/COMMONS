"""The event, who is invited to it, and who comes.

Whether an event is coming, under way, over or cancelled follows from its columns;
there is no state column. An event is cancelled, never deleted. Without a row in
`event_invite`, every member is invited. An event takes its space until `space_until`; the
constraint `ex_event_space_overlap` refuses a second one there before that.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.base.models import Base, Role, Space, User, UTCDateTime, utcnow

TITLE_MAX = 120
AGENDA_MAX = 2000
LINK_MAX = 500
REASON_MAX = 200
YES, MAYBE, NO = "yes", "maybe", "no"
ANSWERS = (YES, MAYBE, NO)


class Event(Base):
    __tablename__ = "event"
    __table_args__ = (
        CheckConstraint("length(trim(title)) > 0", name="ck_event_title"),
        CheckConstraint("ends_at IS NULL OR ends_at > starts_at", name="ck_event_ends_after"),
        CheckConstraint("space_id IS NOT NULL OR call_link IS NOT NULL", name="ck_event_place"),
        CheckConstraint("max_people IS NULL OR max_people > 0", name="ck_event_max_people"),
        CheckConstraint(
            "(cancelled_at IS NULL) = (cancelled_by IS NULL)", name="ck_event_cancelled_by"
        ),
        CheckConstraint(
            "(cancelled_at IS NULL) = (cancel_reason IS NULL)", name="ck_event_cancel_reason"
        ),
        CheckConstraint(
            "space_until IS NULL OR (space_id IS NOT NULL AND space_until > starts_at)",
            name="ck_event_space_until",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(TITLE_MAX))
    agenda: Mapped[str | None] = mapped_column(String(AGENDA_MAX))
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    # Empty when nobody said when it ends: it then counts until its day is over.
    ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    space_id: Mapped[int | None] = mapped_column(ForeignKey("space.id"), index=True)
    # When its space is free again: the end, or without one some hours after the start.
    # Empty without a space, and for an old event whose space another one had already.
    space_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    call_link: Mapped[str | None] = mapped_column(String(LINK_MAX))
    host_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    # How many people can come, guests and the host included; empty: any number.
    max_people: Mapped[int | None] = mapped_column(Integer)
    guests_allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    cancel_reason: Mapped[str | None] = mapped_column(String(REASON_MAX))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    host: Mapped[User] = relationship(foreign_keys=[host_id])
    space: Mapped[Space | None] = relationship()
    invites: Mapped[list[EventInvite]] = relationship(
        cascade="all, delete-orphan", order_by="EventInvite.id"
    )
    answers: Mapped[list[EventAnswer]] = relationship(
        order_by="EventAnswer.answered_at", viewonly=True
    )

    @property
    def is_cancelled(self) -> bool:
        return self.cancelled_at is not None


class EventInvite(Base):
    """A role or a person the event is for, when it is not for every member."""

    __tablename__ = "event_invite"
    __table_args__ = (
        CheckConstraint("(role_id IS NULL) <> (user_id IS NULL)", name="ck_event_invite_whom"),
        UniqueConstraint("event_id", "role_id", name="uq_event_invite_role"),
        UniqueConstraint("event_id", "user_id", name="uq_event_invite_user"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("event.id"))
    role_id: Mapped[int | None] = mapped_column(ForeignKey("role.id"))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))

    role: Mapped[Role | None] = relationship()
    user: Mapped[User | None] = relationship()


class EventAnswer(Base):
    """A member's current answer. `guests` come along from outside, as a number."""

    __tablename__ = "event_answer"
    __table_args__ = (
        CheckConstraint("answer IN ('yes', 'maybe', 'no')", name="ck_event_answer"),
        CheckConstraint(
            "guests = 0 OR (guests > 0 AND answer = 'yes')", name="ck_event_answer_guests"
        ),
    )

    event_id: Mapped[int] = mapped_column(ForeignKey("event.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), primary_key=True, index=True)
    answer: Mapped[str] = mapped_column(String(5))
    guests: Mapped[int] = mapped_column(Integer, default=0)
    answered_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    user: Mapped[User] = relationship()
