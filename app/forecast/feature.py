"""Forecast: when do we run out, and what to stock up."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from zoneinfo import ZoneInfo

from fastapi import FastAPI

from app.base.features import Feature
from app.base.weather import WeatherService
from app.forecast import feed_lines, forecast

WEATHER_WAIT = 30  # seconds; without the weather by then, the forecast runs without it


async def _run(app: FastAPI) -> None:
    """After a start the weather is still on its way, and the day's run is often due."""
    settings, source = app.state.settings, app.state.weather
    if isinstance(source, WeatherService):
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(source.tried.wait(), WEATHER_WAIT)
    await forecast.run_forever(
        app.state.sessionmaker,
        settings.forecast_check_seconds,
        ZoneInfo(settings.timezone),
        lambda: source.forecast if source is not None else None,
    )


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    task = None
    if app.state.settings.forecast_check_seconds > 0:
        task = asyncio.create_task(_run(app))
    try:
        yield
    finally:
        if task is not None:
            task.cancel()


FEATURE = Feature(
    name="forecast",
    lifespan=_lifespan,
    parts={"room_lines": feed_lines.LINES, "level_note": forecast.level_note},
)
