"""Places to sleep: `bed`, `tent` and `van`, and spots that can't be negative.

A bed is fixed in a space; a tent belongs to the community (no owner) or was brought
by a member; a van is brought by a member. Nothing refers to them yet; bookings will.

Revision ID: 0020_places_to_sleep
Revises: 0019_rentals
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0020_places_to_sleep"
down_revision = "0019_rentals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_space_spots", "space", "camping_spots >= 0 AND parking_spots >= 0"
    )
    op.create_table(
        "bed",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("space_id", sa.Integer(), sa.ForeignKey("space.id"), nullable=False),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("capacity BETWEEN 1 AND 20", name="ck_bed_capacity"),
    )
    op.create_index("ix_bed_space_id", "bed", ["space_id"])
    op.create_table(
        "tent",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("property_id", sa.Integer(), sa.ForeignKey("property.id"), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("user.id")),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("spots_needed", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("capacity BETWEEN 1 AND 20", name="ck_tent_capacity"),
        sa.CheckConstraint("spots_needed BETWEEN 1 AND 10", name="ck_tent_spots_needed"),
    )
    op.create_index("ix_tent_property_id", "tent", ["property_id"])
    op.create_index("ix_tent_owner_id", "tent", ["owner_id"])
    op.create_table(
        "van",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("capacity BETWEEN 1 AND 20", name="ck_van_capacity"),
    )
    op.create_index("ix_van_owner_id", "van", ["owner_id"])


def downgrade() -> None:
    op.drop_table("van")
    op.drop_table("tent")
    op.drop_table("bed")
    op.drop_constraint("ck_space_spots", "space", type_="check")
