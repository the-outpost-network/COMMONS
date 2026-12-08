"""A rental ends at its end time.

A rental without an end gets one: its start plus the rental length, which until
now only blocked the thing. Old rentals of vehicles and tools that were never
given back end there too, so they leave every list of what is out. At the end the
member gets a private message through the chat outbox: a `rental_end` row names
the rental, once.

Revision ID: 0021_rental_ends_at_end_time
Revises: 0020_places_to_sleep
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0021_rental_ends_at_end_time"
down_revision = "0020_places_to_sleep"
branch_labels = None
depends_on = None

KINDS = "kind IN ('opened', 'reminder', 'closed', 'cancelled', 'welcome', 'rental_end')"
OLD_KINDS = "kind IN ('opened', 'reminder', 'closed', 'cancelled', 'welcome')"
RENTAL_SUBJECT = (
    "(kind = 'rental_end') = (rental_id IS NOT NULL AND proposal_id IS NULL AND user_id IS NULL)"
)


def upgrade() -> None:
    # The guard trigger allows this: none of these rentals is given back or cancelled.
    op.execute(
        "UPDATE rental SET ends_at = blocks_until "
        "WHERE ends_at IS NULL AND returned_at IS NULL AND cancelled_at IS NULL"
    )
    op.add_column(
        "chat_notification",
        sa.Column("rental_id", sa.Integer(), sa.ForeignKey("rental.id"), nullable=True),
    )
    op.drop_constraint("ck_chat_notification_kind", "chat_notification", type_="check")
    op.create_check_constraint("ck_chat_notification_kind", "chat_notification", KINDS)
    op.create_check_constraint("ck_chat_notification_rental", "chat_notification", RENTAL_SUBJECT)
    op.create_index(
        "uq_chat_notification_rental_end",
        "chat_notification",
        ["rental_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'rental_end'"),
    )


def downgrade() -> None:
    # The ends given to rentals without one stay: they are when those rentals ended.
    op.execute("DELETE FROM chat_notification WHERE kind = 'rental_end'")
    op.drop_index("uq_chat_notification_rental_end", table_name="chat_notification")
    op.drop_constraint("ck_chat_notification_rental", "chat_notification", type_="check")
    op.drop_constraint("ck_chat_notification_kind", "chat_notification", type_="check")
    op.create_check_constraint("ck_chat_notification_kind", "chat_notification", OLD_KINDS)
    op.drop_column("chat_notification", "rental_id")
