"""One table for every message COMMONS sends by itself.

`notification` replaces three tables: `event_feed` (the COMMONS room's lines),
`chat_notification` (private messages: votes, welcomes, a rental that ended) and
`proposal_message` (which chat message shows which vote). Room lines keep their
ids and their text, so the bot neither posts one twice nor skips one; the newest
low or ok line of a category stays its alert state.
Welcomes and rental ends are kept as sent, so none goes out twice. A vote message
that was not sent yet is not carried over: votes now get one row per member.

`notification_preference` holds a member's choice to switch a kind of message
off; without a row it is on.

Revision ID: 0024_notifications
Revises: 0023_vehicles_and_tools
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0024_notifications"
down_revision = "0023_vehicles_and_tools"
branch_labels = None
depends_on = None

SUBJECTS = """
    CASE
        WHEN kind LIKE 'proposal.%' THEN 'proposal'
        WHEN kind IN ('ledger.level_low', 'ledger.level_ok') THEN 'resource_category'
        WHEN kind LIKE 'ledger.%' THEN 'resource_entry'
        WHEN kind LIKE 'rental.%' THEN 'rental'
        WHEN kind = 'forecast.shortage' THEN 'forecast_run'
    END
"""
SUBJECT_IDS = """
    CASE
        WHEN kind LIKE 'proposal.%' THEN (data ->> 'proposal_id')::int
        WHEN kind IN ('ledger.level_low', 'ledger.level_ok') THEN (data ->> 'category_id')::int
        WHEN kind LIKE 'ledger.%' THEN (data ->> 'entry_id')::int
        WHEN kind LIKE 'rental.%' THEN (data ->> 'rental_id')::int
        WHEN kind = 'forecast.shortage' THEN (data ->> 'run_id')::int
    END
"""


def upgrade() -> None:
    op.create_table(
        "notification",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("user.id"), index=True),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("subject_kind", sa.String(30)),
        sa.Column("subject_id", sa.Integer),
        sa.Column("details", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("send_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("chat_message_id", sa.String(255)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_notification_due",
        "notification",
        ["send_at"],
        postgresql_where=sa.text("sent_at IS NULL"),
    )
    op.create_index("ix_notification_subject", "notification", ["subject_kind", "subject_id"])
    op.create_index("ix_notification_chat_message", "notification", ["chat_message_id"])
    op.create_table(
        "notification_preference",
        sa.Column("user_id", sa.Integer, sa.ForeignKey("user.id"), primary_key=True),
        sa.Column("notification_kind", sa.String(40), primary_key=True),
        sa.Column("channel", sa.String(10), primary_key=True),
        sa.Column("enabled", sa.Boolean, nullable=False),
    )

    # The room's lines, with their ids. A private line of the old feed (a reminder
    # to give a thing back) goes to its member; one whose member is gone is dropped.
    op.execute(
        f"""
        INSERT INTO notification
            (id, user_id, kind, subject_kind, subject_id, details, send_at, sent_at, created_at)
        SELECT f.id, u.id, f.kind, {SUBJECTS}, {SUBJECT_IDS},
               (f.data - 'line' - 'to') || jsonb_build_object('text', f.summary),
               f.created_at, f.created_at, f.created_at
        FROM event_feed f
        LEFT JOIN "user" u ON u.matrix_user_id = f.data ->> 'to'
        WHERE NOT f.data ? 'to' OR u.id IS NOT NULL
        """
    )
    op.execute(
        "SELECT setval(pg_get_serial_sequence('notification', 'id'), "
        "GREATEST((SELECT max(id) FROM notification), 1))"
    )
    op.execute(
        """
        INSERT INTO notification
            (user_id, kind, subject_kind, subject_id, details, send_at, sent_at, created_at)
        SELECT user_id, 'welcome', 'user', user_id, '{}'::jsonb,
               created_at, COALESCE(delivered_at, created_at), created_at
        FROM chat_notification WHERE kind = 'welcome'
        """
    )
    op.execute(
        """
        INSERT INTO notification
            (user_id, kind, subject_kind, subject_id, details, send_at, sent_at, created_at)
        SELECT r.user_id, 'rental.ended', 'rental', c.rental_id, '{}'::jsonb,
               c.created_at, COALESCE(c.delivered_at, c.created_at), c.created_at
        FROM chat_notification c JOIN rental r ON r.id = c.rental_id
        WHERE c.kind = 'rental_end'
        """
    )
    # Which room post announced a vote, for the result's reply.
    op.execute(
        """
        UPDATE notification n
        SET chat_message_id = m.event_id, details = n.details || jsonb_build_object('room_id', m.room_id)
        FROM proposal_message m
        WHERE m.kind = 'room' AND n.user_id IS NULL AND n.kind = 'proposal.opened'
          AND n.subject_kind = 'proposal' AND n.subject_id = m.proposal_id
        """
    )
    op.drop_table("proposal_message")
    op.drop_table("chat_notification")
    op.drop_table("event_feed")


def downgrade() -> None:
    """Back to the three tables, empty but for the room's history (best effort)."""
    op.create_table(
        "event_feed",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("user.id")),
        sa.Column("summary", sa.String(500), nullable=False),
        sa.Column("data", JSONB, nullable=False),
    )
    op.execute(
        """
        INSERT INTO event_feed (id, created_at, kind, summary, data)
        SELECT id, created_at, kind, COALESCE(details ->> 'text', ''),
               (details - 'text' - 'facts') || CASE subject_kind
                   WHEN 'proposal' THEN jsonb_build_object('proposal_id', subject_id)
                   WHEN 'resource_category' THEN jsonb_build_object('category_id', subject_id)
                   WHEN 'resource_entry' THEN jsonb_build_object('entry_id', subject_id)
                   WHEN 'rental' THEN jsonb_build_object('rental_id', subject_id)
                   WHEN 'forecast_run' THEN jsonb_build_object('run_id', subject_id)
                   ELSE '{}'::jsonb
               END
        FROM notification WHERE user_id IS NULL
        """
    )
    op.execute(
        "SELECT setval(pg_get_serial_sequence('event_feed', 'id'), "
        "GREATEST((SELECT max(id) FROM event_feed), 1))"
    )
    op.create_table(
        "chat_notification",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("proposal_id", sa.Integer, sa.ForeignKey("proposal.id")),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.Column("reminder_minute", sa.Integer, nullable=False, server_default="0"),
        sa.Column("intro", sa.String(200)),
        sa.Column("reworded_reason", sa.String(200)),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("user.id")),
        sa.Column("rental_id", sa.Integer, sa.ForeignKey("rental.id")),
        sa.UniqueConstraint(
            "proposal_id", "kind", "reminder_minute", name="uq_chat_notification_proposal_kind"
        ),
        sa.CheckConstraint(
            "kind IN ('opened', 'reminder', 'closed', 'cancelled', 'welcome', 'rental_end')",
            name="ck_chat_notification_kind",
        ),
        sa.CheckConstraint(
            "(kind = 'rental_end') = (rental_id IS NOT NULL AND proposal_id IS NULL AND user_id IS NULL)",
            name="ck_chat_notification_rental",
        ),
        sa.CheckConstraint(
            "(kind = 'welcome') = (user_id IS NOT NULL AND proposal_id IS NULL)",
            name="ck_chat_notification_subject",
        ),
    )
    op.create_index(
        "ix_chat_notification_pending",
        "chat_notification",
        ["id"],
        postgresql_where=sa.text("delivered_at IS NULL"),
    )
    op.create_index(
        "uq_chat_notification_welcome",
        "chat_notification",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'welcome'"),
    )
    op.create_index(
        "uq_chat_notification_rental_end",
        "chat_notification",
        ["rental_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'rental_end'"),
    )
    op.execute(
        """
        INSERT INTO chat_notification (kind, user_id, created_at, delivered_at)
        SELECT 'welcome', user_id, created_at, sent_at FROM notification WHERE kind = 'welcome'
        """
    )
    op.execute(
        """
        INSERT INTO chat_notification (kind, rental_id, created_at, delivered_at)
        SELECT 'rental_end', subject_id, created_at, sent_at FROM notification
        WHERE kind = 'rental.ended'
        """
    )
    op.create_table(
        "proposal_message",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("proposal_id", sa.Integer, sa.ForeignKey("proposal.id"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("user.id")),
        sa.Column("room_id", sa.String(255), nullable=False),
        sa.Column("event_id", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("event_id", name="uq_proposal_message_event"),
        sa.CheckConstraint("kind IN ('room', 'direct')", name="ck_proposal_message_kind"),
        sa.CheckConstraint(
            "(kind = 'direct') = (user_id IS NOT NULL)", name="ck_proposal_message_member"
        ),
    )
    op.create_index("ix_proposal_message_proposal", "proposal_message", ["proposal_id"])
    op.drop_table("notification_preference")
    op.drop_table("notification")
