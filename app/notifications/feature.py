"""Notifications: one way for every feature to tell people something."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

from fastapi import FastAPI

from app.base.features import Feature
from app.notifications import internal, outbox
from app.notifications.stream import EventHub


def _setup(app: FastAPI) -> None:
    app.state.event_hub = EventHub()


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.event_hub.start(asyncio.get_running_loop())
    try:
        yield
    finally:
        app.state.event_hub.stop()


FEATURE = Feature(
    name="notifications",
    routers=(internal.router,),
    setup=_setup,
    lifespan=_lifespan,
    parts={"welcome": outbox.queue_welcome},
)
