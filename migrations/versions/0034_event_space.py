"""An event takes its space: until when, and no two events in one space at the same time.

`event.space_until` is when the space is free again: the event's end, or for one without
an end two hours after its start. `ex_event_space_overlap` (which needs `btree_gist`, a
trusted extension) refuses a second event in the space before that; a cancelled event
takes nothing. Of events that overlap already, the one created first keeps the space; the
others stay as they are, without it.

Revision ID: 0034_event_space
Revises: 0033_events
"""

from __future__ import annotations

from datetime import timedelta

import sqlalchemy as sa
from alembic import op

revision = "0034_event_space"
down_revision = "0033_events"
branch_labels = None
depends_on = None

OPEN_EVENT = timedelta(hours=2)


def _give_the_spaces(bind) -> None:
    rows = bind.execute(
        sa.text(
            "SELECT id, space_id, starts_at, ends_at FROM event "
            "WHERE space_id IS NOT NULL AND cancelled_at IS NULL ORDER BY id"
        )
    ).all()
    taken: dict[int, list] = {}
    for event_id, space_id, start, end in rows:
        until = end or start + OPEN_EVENT
        there = taken.setdefault(space_id, [])
        if any(start < u and s < until for s, u in there):
            continue
        there.append((start, until))
        bind.execute(
            sa.text("UPDATE event SET space_until = :until WHERE id = :id"),
            {"until": until, "id": event_id},
        )


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.add_column("event", sa.Column("space_until", sa.DateTime(timezone=True), nullable=True))
    _give_the_spaces(op.get_bind())
    op.create_check_constraint(
        "ck_event_space_until",
        "event",
        "space_until IS NULL OR (space_id IS NOT NULL AND space_until > starts_at)",
    )
    op.execute(
        "ALTER TABLE event ADD CONSTRAINT ex_event_space_overlap EXCLUDE USING gist "
        "(space_id WITH =, tstzrange(starts_at, space_until, '[)') WITH &&) "
        "WHERE (cancelled_at IS NULL AND space_until IS NOT NULL)"
    )


def downgrade() -> None:
    op.drop_constraint("ex_event_space_overlap", "event")
    op.drop_constraint("ck_event_space_until", "event")
    op.drop_column("event", "space_until")
