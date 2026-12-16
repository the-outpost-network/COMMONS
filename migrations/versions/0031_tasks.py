"""The task, and the roles' rights to create, take, give and manage tasks.

Revision ID: 0031_tasks
Revises: 0030_someone_stays_on
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0031_tasks"
down_revision = "0030_someone_stays_on"
branch_labels = None
depends_on = None

# The rights as app/tasks/permissions.py starts them.
RIGHTS = {
    "create_tasks": ("member", "board", "admin"),
    "take_tasks": ("member", "board", "admin"),
    "assign_tasks": ("board", "admin"),
    "manage_tasks": ("board", "admin"),
}


def upgrade() -> None:
    op.create_table(
        "task",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("description", sa.String(1000), nullable=True),
        sa.Column(
            "resource_id", sa.Integer(), sa.ForeignKey("resource_category.id"), nullable=True
        ),
        sa.Column("size", sa.String(20), nullable=True),
        sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column("assigned_to", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("assigned_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("done_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("proposal_id", sa.Integer(), sa.ForeignKey("proposal.id"), nullable=True),
        sa.Column(
            "forecast_run_id", sa.Integer(), sa.ForeignKey("forecast_run.id"), nullable=True
        ),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("length(trim(title)) > 0", name="ck_task_title"),
        sa.CheckConstraint(
            "size IS NULL OR size IN ('hour', 'half_day', 'day_or_more')", name="ck_task_size"
        ),
        sa.CheckConstraint(
            "done_at IS NULL OR cancelled_at IS NULL", name="ck_task_done_or_cancelled"
        ),
        sa.CheckConstraint(
            "(assigned_to IS NULL) = (assigned_at IS NULL)", name="ck_task_assigned_when"
        ),
        sa.CheckConstraint("(done_at IS NULL) = (done_by IS NULL)", name="ck_task_done_by"),
        sa.CheckConstraint(
            "(cancelled_at IS NULL) = (cancelled_by IS NULL)", name="ck_task_cancelled_by"
        ),
    )
    for column in ("resource_id", "due_on", "assigned_to", "proposal_id", "forecast_run_id"):
        op.create_index(f"ix_task_{column}", "task", [column])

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
    op.drop_table("task")
