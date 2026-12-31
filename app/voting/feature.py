"""Voting: proposals and votes, open or secret."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from zoneinfo import ZoneInfo

from fastapi import FastAPI

from app.base.features import Feature, NavLink
from app.i18n import en
from app.voting import (
    chat,
    feed_lines,
    followups,
    governance,
    internal,
    permissions,
    proposals,
    vote_chat,
)


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Proposals close at the end of their window, checked every minute.
    task = asyncio.create_task(
        governance.run_closer(
            app.state.sessionmaker,
            app.state.log_signer,
            tz=ZoneInfo(app.state.settings.timezone),
        )
    )
    try:
        yield
    finally:
        task.cancel()


FEATURE = Feature(
    name="voting",
    routers=(proposals.router, internal.router),
    nav=(NavLink("/proposals", en.PROPOSALS_NAV, "proposals", 30),),
    lifespan=_lifespan,
    parts={
        "permissions": permissions.PERMISSIONS,
        "room_lines": feed_lines.LINES,
        "messages": vote_chat.MESSAGES,
        "taps": vote_chat.TAPS,
        "board_sections": proposals.board_section,
        "chat": chat.CHAT,
        "votes": followups.FOLLOWUPS,
    },
)
