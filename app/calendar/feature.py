"""Calendar: everything with a date, on the web and on the phone."""

from __future__ import annotations

from fastapi import FastAPI

from app.base.features import Feature, NavLink
from app.base.ratelimit import RateLimiter
from app.calendar import calendar_page, phone_calendar
from app.i18n import en


def _setup(app: FastAPI) -> None:
    app.state.fresh_calendar_links = {}  # session -> new phone-calendar link, shown once
    app.state.ics_limiter = RateLimiter(calendar_page.ICS_PER_MINUTE)
    phone_calendar.redact_access_log()


FEATURE = Feature(
    name="calendar",
    routers=(calendar_page.router, calendar_page.old_addresses),
    nav=(NavLink("/calendar", en.CAL_NAV, "calendar", 20),),
    setup=_setup,
)
