"""Bookings: `booking` and `booking_place`, and the rights to book and to confirm.

A booking is someone's time on the property with a place for each of its people.
`ex_booking_overlap` refuses a member's second booking at the same time unless one
is cancelled or declined, also when both are written at the same moment (it needs
`btree_gist`, created in 0005). The built-in roles get the new rights: everyone may
book; the board and admins may confirm, decline and book for others.

Revision ID: 0022_bookings
Revises: 0021_rental_ends_at_end_time
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0022_bookings"
down_revision = "0021_rental_ends_at_end_time"
branch_labels = None
depends_on = None

RIGHTS = {
    "book": ("member", "board", "admin", "visitor"),
    "confirm_bookings": ("board", "admin"),
    "book_for_others": ("board", "admin"),
}


def _when(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True))


def _by(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey("user.id"))


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.create_table(
        "booking",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id")),
        sa.Column("external_id", sa.Integer(), sa.ForeignKey("external.id")),
        sa.Column("arrives_on", sa.Date(), nullable=False),
        sa.Column("leaves_on", sa.Date(), nullable=False),
        _when("arrived_at"),
        _when("left_at"),
        sa.Column("note", sa.String(200)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        _by("created_by"),
        _when("confirmed_at"),
        _by("confirmed_by"),
        _when("declined_at"),
        _by("declined_by"),
        sa.Column("decline_reason", sa.String(200)),
        _when("cancelled_at"),
        _by("cancelled_by"),
        _when("names_removed_at"),
        sa.CheckConstraint("leaves_on > arrives_on", name="ck_booking_days"),
        sa.CheckConstraint(
            "num_nonnulls(user_id, external_id) = 1 OR names_removed_at IS NOT NULL",
            name="ck_booking_for_whom",
        ),
        sa.CheckConstraint(
            "confirmed_at IS NULL OR declined_at IS NULL", name="ck_booking_confirmed_or_declined"
        ),
        sa.CheckConstraint(
            "declined_at IS NULL OR decline_reason IS NOT NULL OR names_removed_at IS NOT NULL",
            name="ck_booking_decline_reason",
        ),
    )
    for column in ("user_id", "external_id", "arrives_on", "leaves_on"):
        op.create_index(f"ix_booking_{column}", "booking", [column])
    op.execute(
        "ALTER TABLE booking ADD CONSTRAINT ex_booking_overlap EXCLUDE USING gist "
        "(user_id WITH =, daterange(arrives_on, leaves_on, '[)') WITH &&) "
        "WHERE (cancelled_at IS NULL AND declined_at IS NULL)"
    )
    op.create_table(
        "booking_place",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("booking_id", sa.Integer(), sa.ForeignKey("booking.id"), nullable=False),
        sa.Column("people", sa.Integer(), nullable=False),
        sa.Column("bed_id", sa.Integer(), sa.ForeignKey("bed.id")),
        sa.Column("space_id", sa.Integer(), sa.ForeignKey("space.id")),
        sa.Column("tent_id", sa.Integer(), sa.ForeignKey("tent.id")),
        sa.Column("van_id", sa.Integer(), sa.ForeignKey("van.id")),
        sa.Column("open_to_share", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint("people BETWEEN 1 AND 20", name="ck_booking_place_people"),
        sa.CheckConstraint(
            "(bed_id IS NOT NULL AND num_nonnulls(space_id, tent_id, van_id) = 0)"
            " OR (bed_id IS NULL AND space_id IS NOT NULL AND num_nonnulls(tent_id, van_id) <= 1)",
            name="ck_booking_place_where",
        ),
    )
    for column in ("booking_id", "bed_id", "space_id", "tent_id", "van_id"):
        op.create_index(f"ix_booking_place_{column}", "booking_place", [column])

    bind = op.get_bind()
    for right, roles in RIGHTS.items():
        bind.execute(
            sa.text(
                "INSERT INTO role_permission (role_id, permission) "
                "SELECT id, :right FROM role WHERE slug = ANY(:roles) ON CONFLICT DO NOTHING"
            ),
            {"right": right, "roles": list(roles)},
        )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text("DELETE FROM role_permission WHERE permission = ANY(:rights)"),
        {"rights": list(RIGHTS)},
    )
    op.drop_table("booking_place")
    op.drop_table("booking")
