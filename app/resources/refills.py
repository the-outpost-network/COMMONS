"""What a task that brings something logs: the `refills` part Resources gives Tasks.

A task can belong to a resource ("Collect firewood"). When it is marked done, the
amount brought is logged here, as an added entry by whoever says it, through
`ledger.add_entry` like every other entry. Tasks only keeps the entry's id, so
tasks work with Resources switched off.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base.models import User
from app.resources import categories, feed_lines, ledger
from app.resources.models import ResourceEntry


class Refills:
    def unit(self, db: Session, resource_id: int) -> str | None:
        """The resource's unit if something can be brought to it now, else None."""
        category = categories.get(db, resource_id)
        if category is None or not category.is_active:
            return None
        if "add" not in ledger.TYPES_FOR_KIND[category.kind]:
            return None
        return category.unit

    def log(
        self, db: Session, member: User, resource_id: int, amount: float, *, channel: str,
        now: datetime,
    ) -> int:  # fmt: skip
        """Log `amount` brought to the resource as `member`; the new entry's id.

        Raises ValueError with a message the member can read.
        """
        category = categories.get(db, resource_id)
        if category is None:
            raise ValueError("unknown resource")
        return ledger.add_entry(db, member, category, "add", amount, channel=channel, now=now).id

    def logged_since(
        self, db: Session, member: User, resource_id: int, since: datetime
    ) -> list[int]:
        """The ids of what `member` added to the resource since then and still counts,
        newest first."""
        found = db.scalars(
            select(ResourceEntry)
            .where(
                ResourceEntry.user_id == member.id,
                ResourceEntry.category_id == resource_id,
                ResourceEntry.entry_type == "add",
                ResourceEntry.created_at >= since,
            )
            .order_by(ResourceEntry.created_at.desc(), ResourceEntry.id.desc())
        )
        return [e.id for e in found if ledger.effective_amount(db, e)]

    def describe(self, db: Session, entry_id: int) -> str | None:
        """The entry as it counts now, e.g. "Nora: Firewood added 3 m³ (#42)"."""
        entry = ledger.get(db, entry_id)
        return feed_lines.entry_line(db, entry) if entry is not None else None


REFILLS = Refills()
