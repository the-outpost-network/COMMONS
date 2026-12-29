"""Bookings: who is on a property when, and where they sleep."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

from fastapi import FastAPI

from app.base.features import Feature, NavLink
from app.base.permissions import MANAGE_SETTINGS
from app.bookings import (
    admin_checklists,
    admin_places,
    arrivals,
    booking_page,
    bookings,
    chat,
    messages,
    permissions,
    plan_page,
    upkeep,
    who_is_here,
)
from app.i18n import en


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    # The same switch as the other background jobs: tests turn them all off.
    tasks = []
    every = app.state.settings.reminder_check_seconds
    if every > 0:
        sm = app.state.sessionmaker
        tasks = [
            asyncio.create_task(upkeep.run_forever(sm)),
            asyncio.create_task(arrivals.run_forever(sm, every)),
        ]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()


FEATURE = Feature(
    name="bookings",
    routers=(admin_places.router, admin_checklists.router, booking_page.router, plan_page.router),
    nav=(NavLink("/bookings", en.BOOKINGS_NAV, "bookings", 15),),
    settings=(
        NavLink("/admin/places", en.PLACES_TITLE, "places", 25, MANAGE_SETTINGS),
        NavLink("/admin/checklists", en.CHECKLISTS_TITLE, "checklists", 26, MANAGE_SETTINGS),
    ),
    lifespan=_lifespan,
    parts={
        "permissions": permissions.PERMISSIONS,
        "member_export": upkeep.export,
        "chat": chat.CHAT,
        "messages": messages.MESSAGES | arrivals.MESSAGES,
        "calendar": who_is_here.CALENDAR,
        "board_sections": who_is_here.board_section,
        "people_per_night": bookings.known_people,
    },
)
