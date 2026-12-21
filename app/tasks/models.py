"""The task: one piece of work one person does, such as collecting firewood.

Whether a task is open, assigned, done or cancelled follows from its columns; there
is no state column. A task is cancelled, never deleted. It may belong to a resource,
follow from a vote, or come from a forecast shortage; usually none of these.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.base.models import Base, User, UTCDateTime, utcnow

TITLE_MAX = 120
DESCRIPTION_MAX = 1000
# A rough size, optional: under an hour, half a day, a day or more.
SIZES = ("hour", "half_day", "day_or_more")


class Task(Base):
    __tablename__ = "task"
    __table_args__ = (
        CheckConstraint("length(trim(title)) > 0", name="ck_task_title"),
        CheckConstraint(
            "size IS NULL OR size IN ('hour', 'half_day', 'day_or_more')", name="ck_task_size"
        ),
        CheckConstraint(
            "done_at IS NULL OR cancelled_at IS NULL", name="ck_task_done_or_cancelled"
        ),
        CheckConstraint(
            "(assigned_to IS NULL) = (assigned_at IS NULL)", name="ck_task_assigned_when"
        ),
        CheckConstraint("(done_at IS NULL) = (done_by IS NULL)", name="ck_task_done_by"),
        CheckConstraint(
            "(cancelled_at IS NULL) = (cancelled_by IS NULL)", name="ck_task_cancelled_by"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(TITLE_MAX))
    description: Mapped[str | None] = mapped_column(String(DESCRIPTION_MAX))
    resource_id: Mapped[int | None] = mapped_column(ForeignKey("resource_category.id"), index=True)
    size: Mapped[str | None] = mapped_column(String(20))
    due_on: Mapped[date | None] = mapped_column(Date, index=True)
    assigned_to: Mapped[int | None] = mapped_column(ForeignKey("user.id"), index=True)
    # Who gave it to them: themselves when they took it.
    assigned_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    assigned_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    done_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    done_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    proposal_id: Mapped[int | None] = mapped_column(ForeignKey("proposal.id"), index=True)
    forecast_run_id: Mapped[int | None] = mapped_column(ForeignKey("forecast_run.id"), index=True)
    # What was brought, logged when the task was marked done (a refill task).
    entry_id: Mapped[int | None] = mapped_column(ForeignKey("resource_entry.id"), index=True)
    # Empty when COMMONS created it from a forecast.
    created_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    assignee: Mapped[User | None] = relationship(foreign_keys=[assigned_to])
    creator: Mapped[User | None] = relationship(foreign_keys=[created_by])

    @property
    def is_cancelled(self) -> bool:
        return self.cancelled_at is not None

    @property
    def is_done(self) -> bool:
        return self.done_at is not None

    @property
    def is_open(self) -> bool:
        """Nobody has it, and it is neither done nor cancelled."""
        return self.assigned_to is None and not self.is_done and not self.is_cancelled

    @property
    def is_assigned(self) -> bool:
        """Someone has it, and it is neither done nor cancelled."""
        return self.assigned_to is not None and not self.is_done and not self.is_cancelled
