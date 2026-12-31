"""Events: what happens when and where, and who comes.

The event and its rules (events.py), the Events pages (event_page.py), the chat
(chat.py), the calendar on the web and the phone (dates.py), and what COMMONS tells
people: the invitation, what changed (messages.py), and the reminders before it starts
(reminders.py).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

from fastapi import FastAPI

from app.base.features import Feature, NavLink
from app.events import chat, dates, event_page, events, messages, permissions, reminders
from app.i18n import en


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    # The same switch as the other background jobs: tests turn them all off.
    every = app.state.settings.reminder_check_seconds
    job = None
    if every > 0:
        job = asyncio.create_task(reminders.run_forever(app.state.sessionmaker, every))
    try:
        yield
    finally:
        if job is not None:
            job.cancel()


FEATURE = Feature(
    name="events",
    routers=(event_page.router,),
    nav=(NavLink("/events", en.EVENTS_NAV, "events", 18),),
    lifespan=_lifespan,
    parts={
        "calendar": dates.CALENDAR,
        "chat": chat.CHAT,
        "board_sections": event_page.board_section,
        "permissions": permissions.PERMISSIONS,
        "member_export": events.export,
        "messages": messages.MESSAGES,
        "taps": messages.TAPS,
        "room_lines": messages.LINES,
    },
)
