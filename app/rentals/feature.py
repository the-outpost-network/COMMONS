"""Rentals: renting vehicles and tools."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

from fastapi import FastAPI

from app.base.features import Feature, NavLink
from app.i18n import en
from app.rentals import (
    admin_messages,
    admin_rentable,
    chat,
    community_file,
    contributions,
    end_messages,
    feed_lines,
    permissions,
    rentables,
)


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = app.state.settings
    task = None
    if settings.reminder_check_seconds > 0:
        task = asyncio.create_task(
            end_messages.run_forever(app.state.sessionmaker, settings.reminder_check_seconds)
        )
    try:
        yield
    finally:
        if task is not None:
            task.cancel()


FEATURE = Feature(
    name="rentals",
    routers=(admin_rentable.router, admin_rentable.old_addresses),
    settings=(
        NavLink("/admin/rentable", en.RENTABLE_TITLE, "rentable", 20, permissions.MANAGE_RENTABLES),
    ),
    lifespan=_lifespan,
    parts={
        "permissions": permissions.PERMISSIONS,
        "room_lines": feed_lines.LINES,
        "messages": end_messages.MESSAGES | admin_messages.MESSAGES,
        "quiet_hours": lambda db: (
            rentables.settings(db).quiet_hours_start,
            rentables.settings(db).quiet_hours_end,
        ),
        "thing_names": rentables.names,
        "quiet_hours_end": lambda db: rentables.settings(db).quiet_hours_end,
        "contributions": contributions.section,
        "badge_counters": contributions.COUNTERS,
        "member_export": contributions.export,
        "community_yaml": community_file.SECTION,
        "chat": chat.CHAT,
    },
)
