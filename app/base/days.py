"""Days as a member names them: "friday", "monday next week", "tomorrow".

The model passes a day on in the member's own words and code finds the date: a small
model gets the date of "Friday" wrong, even with the coming days written out for it.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from app.i18n import en

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_NEAR = {"yesterday": -1, "today": 0, "tomorrow": 1}
_NAME = "|".join(f"{day}|{day[:3]}" for day in WEEKDAYS)
_WEEKDAY = re.compile(rf"(?:on |this |coming )?({_NAME})")
_NEXT_WEEK = re.compile(rf"(?:on )?({_NAME}),? (?:of )?next week|next week,? (?:on )?({_NAME})")
_NEXT = re.compile(rf"next ({_NAME})")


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


def _plain(value: str) -> str:
    return " ".join(value.casefold().split())


def _number(name: str) -> int:
    return next(n for n, day in enumerate(WEEKDAYS) if day.startswith(name))


def _text(day: date) -> str:
    return f"{day:%A} {day.day} {day:%B}, {day.isoformat()}"
