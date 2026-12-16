"""What a role may do with tasks (app/base/permissions.py).

Handing back a task one has, and marking it done, need no right of their own: they
belong to whoever has the task.
"""

from __future__ import annotations

from app.base.permissions import GOVERNING, MEMBERS, Permission

CREATE_TASKS = "create_tasks"
TAKE_TASKS = "take_tasks"
ASSIGN_TASKS = "assign_tasks"
MANAGE_TASKS = "manage_tasks"

PERMISSIONS = (
    Permission(
        CREATE_TASKS,
        "Create a task, and change or cancel it while nobody else has it.",
        MEMBERS,
    ),
    Permission(TAKE_TASKS, "Take an open task.", MEMBERS),
    Permission(ASSIGN_TASKS, "Give a task to someone else.", GOVERNING),
    Permission(MANAGE_TASKS, "Change, cancel or mark done any task.", GOVERNING),
)
