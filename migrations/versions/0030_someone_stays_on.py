"""Whether someone else is still on the property when a member leaves.

Revision ID: 0030_someone_stays_on
Revises: 0029_checklists
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0030_someone_stays_on"
down_revision = "0029_checklists"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("booking", sa.Column("someone_stays_on", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("booking", "someone_stays_on")
