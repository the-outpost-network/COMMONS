"""Forecast: when do we run out, and what to stock up."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from zoneinfo import ZoneInfo

from fastapi import FastAPI

from app.base.features import Feature
from app.forecast import feed_lines, forecast


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = app.state.settings
    task = None
    if settings.forecast_check_seconds > 0:
        task = asyncio.create_task(
            forecast.run_forever(
                app.state.sessionmaker,
                settings.forecast_check_seconds,
                ZoneInfo(settings.timezone),
            )
        )
    try:
        yield
    finally:
        if task is not None:
            task.cancel()


FEATURE = Feature(
    name="forecast",
    lifespan=_lifespan,
    parts={"feed_lines": feed_lines.LINES, "level_note": forecast.level_note},
)
