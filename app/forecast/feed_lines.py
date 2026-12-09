"""How Forecast reads in the COMMONS room: a coming shortage."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.base.events import Event
from app.base.textfmt import number
from app.forecast import forecast
from app.forecast.models import ForecastRun
from app.i18n import en
from app.notifications.feed import RoomLine
from app.resources.models import ResourceCategory


def _amount(value: float, unit: str) -> str:
    return f"{number(value)} {unit}"


def _forecast_item(db: Session, e: Event) -> dict[str, Any] | None:
    """A new likely shortage: once per crossing (app/forecast/forecast.py decides when)."""
    r = db.get(ForecastRun, e.data["run_id"])
    c = db.get(ResourceCategory, e.data["category_id"])
    if r is None or c is None or r.shortage_on is None:
        return None
    span = forecast.range_text(r)
    basis = forecast.basis_text(r)
    return {
        "summary": en.FEED_FORECAST.format(
            name=c.name,
            threshold=_amount(c.shortage_threshold, c.unit),
            day=forecast.day_text(r.shortage_on),
            basis=f"{span}; {basis}" if span else basis,
        ),
        "category_id": c.id,
    }


LINES = {"forecast.shortage": RoomLine(("forecast_run", "run_id"), _forecast_item)}
