"""Days and times as a member names them: "friday", "monday next week", "tomorrow 18:00".

The model passes a day on in the member's own words and code finds the date: a small
model gets the date of "Friday" wrong, even with the coming days written out for it.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.i18n import en

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_NEAR = {"yesterday": -1, "today": 0, "tomorrow": 1}
_NAME = "|".join(f"{day}|{day[:3]}" for day in WEEKDAYS)
_WEEKDAY = re.compile(rf"(?:on |this |coming )?({_NAME})")
_NEXT_WEEK = re.compile(rf"(?:on )?({_NAME}),? (?:of )?next week|next week,? (?:on )?({_NAME})")
_NEXT = re.compile(rf"next ({_NAME})")
# "2026-12-07 14:00", as the tools ask for it.
_CLOCK = re.compile(r"\s*(\d{1,2}:\d{2})\s*")
_WHEN = re.compile(r"\s*(\S.*?)(?: at |[ T])\s*(\d{1,2}):(\d{2})\s*")


def is_weekday(value: str) -> bool:
    """Whether `value` names a day of the week and leaves open which one."""
    return _WEEKDAY.fullmatch(_plain(value)) is not None


def read_day(value: str, today: date, *, over: bool = False) -> date:
    """The day `value` names. A day of the week is the next one, today included; with
    `over`, for what has happened already, the last one. ValueError, in words for the
    model, if it isn't clear which day is meant."""
    text = _plain(value)
    if text in _NEAR:
        return today + timedelta(days=_NEAR[text])
    if m := _WEEKDAY.fullmatch(text):
        ahead = (_number(m.group(1)) - today.weekday()) % 7
        return today + timedelta(days=ahead - 7 if over and ahead else ahead)
    if m := _NEXT_WEEK.fullmatch(text):
        monday = today + timedelta(days=7 - today.weekday())
        return monday + timedelta(days=_number(m.group(1) or m.group(2)))
    if m := _NEXT.fullmatch(text):
        first = read_day(m.group(1), today + timedelta(days=1))
        raise ValueError(
            en.DAY_WHICH_ONE.format(
                value=value.strip(), first=_text(first), second=_text(first + timedelta(days=7))
            )
        )
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(en.DAY_NOT_ONE.format(value=value.strip())) from None


def check_as_said(value: str, said: str) -> None:
    """ValueError if `value` is a date the model worked out itself and got wrong: the
    member's message names a day of the week, and the date is another one."""
    try:
        day = date.fromisoformat(_plain(value))
    except ValueError:
        return
    named = [d for d in WEEKDAYS if re.search(rf"\b{d}\b", said.casefold())]
    if named and WEEKDAYS[day.weekday()] not in named:
        raise ValueError(
            en.DAY_NOT_AS_SAID.format(
                value=value.strip(), is_day=f"{day:%A}", said=" / ".join(named)
            )
        )


def read_time(value: str, tz: ZoneInfo, now: datetime, after: datetime | None = None) -> datetime:
    """ "friday 14:00" or "2026-12-07 14:00" in the community's time zone, as UTC. A day
    of the week is the first one after `after`, or after now."""
    clock = _CLOCK.fullmatch(value) if after is not None else None
    if clock:
        # "18:00 to 20:00": the same day, or past midnight.
        value = f"{after.astimezone(tz):%A} {clock.group(1)}".lower()
    m = _WHEN.fullmatch(value)
    if m is None:
        raise ValueError(en.TIME_NOT_ONE.format(value=value))
    named, hour, minute = m.group(1), int(m.group(2)), int(m.group(3))
    if hour > 23 or minute > 59:
        raise ValueError(en.TIME_NOT_ONE.format(value=value))
    weekday = is_weekday(named)
    earliest = after if after is not None and weekday else now
    day = read_day(named, earliest.astimezone(tz).date())
    found = datetime.combine(day, time(hour, minute), tz)
    if weekday and found <= earliest:
        found = datetime.combine(day + timedelta(days=1 if clock else 7), time(hour, minute), tz)
    return found.astimezone(UTC)


def _plain(value: str) -> str:
    return " ".join(value.casefold().split())


def _number(name: str) -> int:
    return next(n for n, day in enumerate(WEEKDAYS) if day.startswith(name))


def _text(day: date) -> str:
    return f"{day:%A} {day.day} {day:%B}, {day.isoformat()}"
