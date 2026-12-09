"""Only users take part, and members rent vehicles and tools, not spaces.

`external` held contacts without an account; nothing refers to them any more, and
a person without an account does nothing in COMMONS. A space is no longer rented:
it will be reserved with an event. The things of type "space" are archived and
keep their rentals; the database refuses an active one. Their spaces stay on the
property.

Revision ID: 0023_vehicles_and_tools
Revises: 0022_bookings
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0023_vehicles_and_tools"
down_revision = "0022_bookings"
branch_labels = None
depends_on = None

TYPES = "type IN ('vehicle', 'tool') OR (type = 'space' AND archived_at IS NOT NULL)"
OLD_TYPES = "type IN ('space', 'vehicle', 'tool')"


def upgrade() -> None:
    op.drop_table("external")
    op.execute("UPDATE rentable SET archived_at = now() WHERE type = 'space' AND archived_at IS NULL")
    op.drop_constraint("ck_rentable_type", "rentable", type_="check")
    op.create_check_constraint("ck_rentable_type", "rentable", TYPES)


def downgrade() -> None:
    op.drop_constraint("ck_rentable_type", "rentable", type_="check")
    op.create_check_constraint("ck_rentable_type", "rentable", OLD_TYPES)
    op.create_table(
        "external",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("email", sa.String(254)),
        sa.Column("phone", sa.String(40)),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
    )
