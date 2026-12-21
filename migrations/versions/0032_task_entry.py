"""The entry a refill task logged when it was marked done.

Revision ID: 0032_task_entry
Revises: 0031_tasks
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0032_task_entry"
down_revision = "0031_tasks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "task",
        sa.Column("entry_id", sa.Integer(), sa.ForeignKey("resource_entry.id"), nullable=True),
    )
    op.create_index("ix_task_entry_id", "task", ["entry_id"])


def downgrade() -> None:
    op.drop_index("ix_task_entry_id", table_name="task")
    op.drop_column("task", "entry_id")
