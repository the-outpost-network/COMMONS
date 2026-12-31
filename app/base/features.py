"""The features this COMMONS has, and what each adds to the Base.

The Base never imports a feature. It reaches them only through this module: each
feature package has a `feature.py` with one `FEATURE`, loaded here by name, and the
Base collects what they add: pages, menu entries, background jobs, sections of
community.yaml, how their decision-log lines read, chat tools and more.

Whether a feature is on is a community setting (`feature.<name>`), on unless it is
set to false. A feature that is off shows no pages, answers no chat requests and
sends no messages. Its tables and history stay.
"""

from __future__ import annotations

import contextlib
import importlib
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session, sessionmaker

from app.base.models import ConfigKV, User

if TYPE_CHECKING:
    from fastapi import FastAPI

INSTALLED = (
    "notifications",
    "resources",
    "forecast",
    "rentals",
    "bookings",
    "tasks",
    "events",
    "calendar",
    "voting",
    "badges",
)
KEY_PREFIX = "feature."


@dataclass(frozen=True)
class NavLink:
    href: str
    label: str
    # What a page passes to its template (`nav`, or `section` in the settings) to
    # mark the link as the current one.
    key: str
    # Where the link goes among the Base's and the other features' links.
    position: int
    # Shown only to those with this right (app/base/permissions.py); None: everyone.
    permission: str | None = None


@dataclass(frozen=True)
class Feature:
    name: str
    routers: tuple[APIRouter, ...] = ()
    nav: tuple[NavLink, ...] = ()
    # Tabs on the admin's settings pages.
    settings: tuple[NavLink, ...] = ()
    # Runs once when the app is built, e.g. to put a limiter on app.state.
    setup: Callable[[FastAPI], None] | None = None
    # Runs while the app runs: starts background jobs and stops them again.
    lifespan: Callable[[FastAPI], contextlib.AbstractAsyncContextManager[None]] | None = None
    # The signed-in start page (/), if this feature has one.
    home: Callable[..., Any] | None = None
    # Anything else a Base module asks the features for, by a name that module defines.
    parts: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PageSection:
    """A section a feature adds to a page of the Base or of another feature."""

    template: str
    data: Any = None


@dataclass(frozen=True)
class DayLine:
    """What a feature shows on one day of the calendar, besides the rentals."""

    text: str
    short: str | None = None  # in the month view, instead of the text
    sub: str | None = None  # a second line in the month view
    details: tuple[str, ...] = ()  # the week view lists these under it
    href: str | None = None


@dataclass(frozen=True)
class AllDayEntry:
    """An entry of whole days in a member's phone calendar."""

    uid: str  # phones recognise an entry by it: never change it for the same thing
    first: date
    last: date  # included
    summary: str
    description: str
    changed: datetime | None  # None: unknown, so the phone takes it as it is now
    location: str | None = None
    link: tuple[str, str] | None = None  # what the page is for, and its path


@dataclass(frozen=True)
class TimedEntry:
    """An entry with a start and an end in a member's phone calendar."""

    uid: str  # as in AllDayEntry
    starts: datetime
    ends: datetime | None  # None: nobody said when it ends
    summary: str
    description: str
    changed: datetime | None  # as in AllDayEntry
    location: str | None = None
    link: tuple[str, str] | None = None
    busy: bool = True  # whether the phone counts the member as busy then


@dataclass(frozen=True)
class CalendarSource:
    """A feature's `calendar` part: what it adds to the calendar and the phone link."""

    key: str  # the calendar's filter: /calendar?type=<key>
    label: str
    nothing: str  # what a day without any says when only these are shown
    # The days from first to last (included) that have something, as `member` may see them.
    days: Callable[[Session, User, date, date], dict[date, list[DayLine]]]
    # The member's own entries that end on the given day or later.
    phone: Callable[[Session, User, date], list[AllDayEntry | TimedEntry]]


def key(name: str) -> str:
    return KEY_PREFIX + name


@cache
def installed() -> tuple[Feature, ...]:
    return tuple(importlib.import_module(f"app.{n}.feature").FEATURE for n in INSTALLED)


def template_dirs() -> list[Path]:
    """Every installed feature's page templates (a feature that is off has no pages)."""
    app_dir = Path(__file__).resolve().parents[1]
    return [app_dir / n / "templates" for n in INSTALLED if (app_dir / n / "templates").is_dir()]


def load_tables() -> None:
    """Register every feature's tables on the Base metadata (migrations need them all)."""
    for name in INSTALLED:
        importlib.import_module(f"app.{name}.models")


def is_on(db: Session, name: str) -> bool:
    row = db.get(ConfigKV, key(name))
    return row is None or row.value_json is not False


def is_on_now(sm: sessionmaker[Session], name: str) -> bool:
    """For background jobs: whether the feature is on at this moment."""
    with sm() as db:
        return is_on(db, name)


def switched_on(db: Session) -> list[Feature]:
    return [f for f in installed() if is_on(db, f.name)]


def parts(db: Session, part: str) -> list[Any]:
    """What the features that are on add under `part`, in the order of INSTALLED."""
    return [f.parts[part] for f in switched_on(db) if part in f.parts]


def all_parts(part: str) -> list[Any]:
    """What every installed feature adds under `part`, on or off (e.g. to read old records)."""
    return [f.parts[part] for f in installed() if part in f.parts]


def requires(name: str) -> Callable[..., None]:
    """A route dependency: the feature's pages answer 404 while it is off."""

    def check(request: Request) -> None:
        with request.app.state.sessionmaker() as db:
            if not is_on(db, name):
                raise HTTPException(status_code=404)

    return check


def include(app: FastAPI) -> None:
    for feature in installed():
        if feature.setup is not None:
            feature.setup(app)
        for router in feature.routers:
            app.include_router(router, dependencies=[Depends(requires(feature.name))])


@contextlib.asynccontextmanager
async def running(app: FastAPI) -> AsyncIterator[None]:
    async with contextlib.AsyncExitStack() as stack:
        for feature in installed():
            if feature.lifespan is not None:
                await stack.enter_async_context(feature.lifespan(app))
        yield
