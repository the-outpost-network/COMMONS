"""Rentals: renting spaces, vehicles and tools."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

from fastapi import FastAPI

from app.base.features import Feature, NavLink
from app.i18n import en
from app.rentals import (
    admin_bookable,
    bookables,
    chat,
    community_file,
    contributions,
    feed_lines,
    permissions,
    reminders,
)


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = app.state.settings
    task = None
    if settings.reminder_check_seconds > 0:
        task = asyncio.create_task(
            reminders.run_forever(app.state.sessionmaker, settings.reminder_check_seconds)
        )
    try:
        yield
    finally:
        if task is not None:
            task.cancel()


FEATURE = Feature(
    name="rentals",
    routers=(admin_bookable.router,),
    settings=(
        NavLink("/admin/bookable", en.BOOKABLE_TITLE, "bookable", 20, permissions.MANAGE_RENTABLES),
    ),
    lifespan=_lifespan,
    parts={
        "permissions": permissions.PERMISSIONS,
        "feed_lines": feed_lines.LINES,
        "thing_names": bookables.names,
        "quiet_hours_end": lambda db: bookables.settings(db).quiet_hours_end,
        "contributions": contributions.section,
        "badge_counters": contributions.COUNTERS,
        "member_export": contributions.export,
        "community_yaml": community_file.SECTION,
        "chat": chat.CHAT,
    },
)
