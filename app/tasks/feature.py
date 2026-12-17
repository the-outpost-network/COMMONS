"""Tasks: work one person does, such as collecting firewood.

The task and its rules (tasks.py), the Tasks page (task_page.py)
and the private chat (chat.py).
"""

from __future__ import annotations

from app.base.features import Feature, NavLink
from app.i18n import en
from app.tasks import chat, permissions, task_page, tasks

FEATURE = Feature(
    name="tasks",
    routers=(task_page.router,),
    nav=(NavLink("/tasks", en.TASKS_NAV, "tasks", 17),),
    parts={
        "board_sections": task_page.board_section,
        "chat": chat.CHAT,
        "permissions": permissions.PERMISSIONS,
        "member_export": tasks.export,
    },
)
