"""What was known about the weather and the people when a forecast ran.

Each run keeps a copy in `forecast_run.inputs["conditions"]`. The model doesn't use
it yet. It is collected now because it can't be fetched later: SMHI has no past
forecasts, and bookings change. There is no table of its own; `past_days` puts the
copies together again. Only the number of people is kept, never who.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import features
from app.base.weather import Forecast, by_day
from app.forecast.models import ForecastRun

KEY = "conditions"
# How far back a run may lie and still say something about a day: SMHI's forecast
# ends after 10 days, and older guesses about the people are worth little.
OUTLOOK = timedelta(days=11)


@dataclass(frozen=True)
class Conditions:
    """One day. None means that nobody knew, not zero."""

    weather: dict[str, float | None] | None = None  # see weather.by_day
    people: int | None = None  # sleeping there, from this day to the next


def collect(
    db: Session, weather: Forecast | None, now: datetime, tz: ZoneInfo, days_ahead: int
) -> dict[str, Any]:
    """The copy for one run. People start with last night, which is certain by now."""
    today = now.astimezone(tz).date()
    people = None
    for per_night in features.parts(db, "people_per_night"):
        people = per_night(db, today - timedelta(days=1), today + timedelta(days=days_ahead))
    return {
        "weather_as_of": weather.fetched_at.isoformat() if weather else None,
        "weather": {d.isoformat(): v for d, v in by_day(weather, tz).items()} if weather else None,
        "people": None if people is None else {d.isoformat(): n for d, n in people.items()},
    }


def past_days(db: Session, first: date, last: date, tz: ZoneInfo) -> dict[date, Conditions]:
    """Weather and people for every day from `first` to `last`, also those with nothing.

    Many runs say something about the same day; the latest one counts. So a day the
    weather service couldn't be reached has the weather forecast for it before.
    """
    start = datetime.combine(first, datetime.min.time(), tz) - OUTLOOK
    end = datetime.combine(last + timedelta(days=2), datetime.min.time(), tz)
    weather: dict[str, dict[str, float | None]] = {}
    people: dict[str, int] = {}
    for kept in db.scalars(
        select(ForecastRun.inputs[KEY])
        .where(ForecastRun.created_at >= start, ForecastRun.created_at < end)
        .where(ForecastRun.inputs.has_key(KEY))
        .order_by(ForecastRun.created_at, ForecastRun.id)
    ):
        weather.update(kept["weather"] or {})
        people.update(kept["people"] or {})
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    return {d: Conditions(weather.get(d.isoformat()), people.get(d.isoformat())) for d in days}
