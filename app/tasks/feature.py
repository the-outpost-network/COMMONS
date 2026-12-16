"""Tasks: work one person does, such as collecting firewood.

This is the task and its rules; the pages, the chat and the messages build on it.
"""

from __future__ import annotations

from app.base.features import Feature
from app.tasks import permissions, tasks

FEATURE = Feature(
    name="tasks",
    parts={
        "permissions": permissions.PERMISSIONS,
        "member_export": tasks.export,
    },
)
