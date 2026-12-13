"""Drafts the assistant writes down for a member: a vote or a stay that waits for
their yes in a later message.

Revision ID: 0025_chat_drafts
Revises: 0024_notifications
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0025_chat_drafts"
down_revision = "0024_notifications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_draft",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("details", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_chat_draft_user_id", "chat_draft", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_chat_draft_user_id", table_name="chat_draft")
    op.drop_table("chat_draft")
