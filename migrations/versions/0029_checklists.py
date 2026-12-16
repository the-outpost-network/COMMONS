"""The checklists for arriving and leaving, and what members ticked off.

Revision ID: 0029_checklists
Revises: 0028_ballots
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0029_checklists"
down_revision = "0028_ballots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "checklist_point",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("checklist", sa.String(20), nullable=False),
        sa.Column("text", sa.String(300), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("only_space_id", sa.Integer(), sa.ForeignKey("space.id"), nullable=True),
        sa.Column("only_place_kind", sa.String(20), nullable=True),
        sa.Column("only_last_to_leave", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "checklist IN ('arriving', 'leaving')", name="ck_checklist_point_checklist"
        ),
        sa.CheckConstraint(
            "only_place_kind IS NULL"
            " OR only_place_kind IN ('bed', 'our_tent', 'own_tent', 'own_van')",
            name="ck_checklist_point_place_kind",
        ),
    )
    op.create_index("ix_checklist_point_only_space_id", "checklist_point", ["only_space_id"])
    op.create_table(
        "checklist_tick",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "booking_id",
            sa.Integer(),
            sa.ForeignKey("booking.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "point_id",
            sa.Integer(),
            sa.ForeignKey("checklist_point.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("ticked_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("booking_id", "point_id", name="uq_checklist_tick_booking_point"),
    )
    op.create_index("ix_checklist_tick_booking_id", "checklist_tick", ["booking_id"])
    op.create_index("ix_checklist_tick_point_id", "checklist_tick", ["point_id"])


def downgrade() -> None:
    op.drop_index("ix_checklist_tick_point_id", table_name="checklist_tick")
    op.drop_index("ix_checklist_tick_booking_id", table_name="checklist_tick")
    op.drop_table("checklist_tick")
    op.drop_index("ix_checklist_point_only_space_id", table_name="checklist_point")
    op.drop_table("checklist_point")
