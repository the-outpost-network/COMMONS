"""The event, who is invited, the answers, and the roles' rights to create, answer and
manage events.

Revision ID: 0033_events
Revises: 0032_task_entry
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0033_events"
down_revision = "0032_task_entry"
branch_labels = None
depends_on = None

# The rights as app/events/permissions.py starts them.
RIGHTS = {
    "create_events": ("member", "board", "admin"),
    "answer_events": ("member", "board", "admin"),
    "manage_events": ("board", "admin"),
}


def upgrade() -> None:
    op.create_table(
        "event",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("agenda", sa.String(2000), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("space_id", sa.Integer(), sa.ForeignKey("space.id"), nullable=True),
        sa.Column("call_link", sa.String(500), nullable=True),
        sa.Column("host_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("max_people", sa.Integer(), nullable=True),
        sa.Column("guests_allowed", sa.Boolean(), nullable=False),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("cancel_reason", sa.String(200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("length(trim(title)) > 0", name="ck_event_title"),
        sa.CheckConstraint("ends_at IS NULL OR ends_at > starts_at", name="ck_event_ends_after"),
        sa.CheckConstraint("space_id IS NOT NULL OR call_link IS NOT NULL", name="ck_event_place"),
        sa.CheckConstraint("max_people IS NULL OR max_people > 0", name="ck_event_max_people"),
        sa.CheckConstraint(
            "(cancelled_at IS NULL) = (cancelled_by IS NULL)", name="ck_event_cancelled_by"
        ),
        sa.CheckConstraint(
            "(cancelled_at IS NULL) = (cancel_reason IS NULL)", name="ck_event_cancel_reason"
        ),
    )
    for column in ("starts_at", "space_id", "host_id"):
        op.create_index(f"ix_event_{column}", "event", [column])

    op.create_table(
        "event_invite",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_id", sa.Integer(), sa.ForeignKey("event.id"), nullable=False),
        sa.Column("role_id", sa.Integer(), sa.ForeignKey("role.id"), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.CheckConstraint("(role_id IS NULL) <> (user_id IS NULL)", name="ck_event_invite_whom"),
        sa.UniqueConstraint("event_id", "role_id", name="uq_event_invite_role"),
        sa.UniqueConstraint("event_id", "user_id", name="uq_event_invite_user"),
    )

    op.create_table(
        "event_answer",
        sa.Column("event_id", sa.Integer(), sa.ForeignKey("event.id"), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id"), primary_key=True),
        sa.Column("answer", sa.String(5), nullable=False),
        sa.Column("guests", sa.Integer(), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("answer IN ('yes', 'maybe', 'no')", name="ck_event_answer"),
        sa.CheckConstraint(
            "guests = 0 OR (guests > 0 AND answer = 'yes')", name="ck_event_answer_guests"
        ),
    )
    op.create_index("ix_event_answer_user_id", "event_answer", ["user_id"])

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
    op.drop_table("event_answer")
    op.drop_table("event_invite")
    op.drop_table("event")
