"""Chats with COMMONS as the model saw them, tool calls included.

Revision ID: 0026_chat_messages
Revises: 0025_chat_drafts
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0026_chat_messages"
down_revision = "0025_chat_drafts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_message",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("thread", sa.String(300), nullable=False),
        sa.Column("author_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("message", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_chat_message_thread", "chat_message", ["thread"])
    op.create_index("ix_chat_message_author_id", "chat_message", ["author_id"])
    op.create_index("ix_chat_message_created_at", "chat_message", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_chat_message_created_at", table_name="chat_message")
    op.drop_index("ix_chat_message_author_id", table_name="chat_message")
    op.drop_index("ix_chat_message_thread", table_name="chat_message")
    op.drop_table("chat_message")
