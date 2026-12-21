"""Tasks: work one person does, such as collecting firewood.

The task and its rules (tasks.py), the Tasks page (task_page.py), the private
chat (chat.py) and what COMMONS tells people about tasks (messages.py).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

from fastapi import FastAPI

from app.base.features import Feature, NavLink
from app.i18n import en
from app.tasks import chat, messages, permissions, task_page, tasks


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    # The same switch as the other background jobs: tests turn them all off.
    every = app.state.settings.reminder_check_seconds
    job = None
    if every > 0:
        job = asyncio.create_task(messages.run_forever(app.state.sessionmaker, every))
    try:
        yield
    finally:
        if job is not None:
            job.cancel()


FEATURE = Feature(
    name="tasks",
    routers=(task_page.router,),
    nav=(NavLink("/tasks", en.TASKS_NAV, "tasks", 17),),
    lifespan=_lifespan,
    parts={
        "board_sections": task_page.board_section,
        "chat": chat.CHAT,
        "tasks_for_resource": chat.for_resource,
        "vote_sections": task_page.vote_section,
        "permissions": permissions.PERMISSIONS,
        "member_export": tasks.export,
        "messages": messages.MESSAGES,
        "room_lines": messages.LINES,
    },
)
