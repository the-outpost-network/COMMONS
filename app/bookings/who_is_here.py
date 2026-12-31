"""Who is here, and who is coming: on the calendar, the board, the phone link and in chat.

All of them read `app.bookings.presence`, which decides what each person may see.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.base.features import AllDayEntry, CalendarSource, DayLine, PageSection
from app.base.models import User
from app.bookings import bookings, presence
from app.bookings.presence import Here
from app.i18n import en

COMING_DAYS = 14
COMING_SHOWN = 8


def people(n: int) -> str:
    return en.BOOKINGS_ONE_PERSON if n == 1 else en.BOOKINGS_N_PEOPLE.format(n=n)


def describe(here: Here, day: date | None = None) -> str:
    """ "Nina, 2 people · arrives · Bunk 1 in the Guest room": what the viewer may see."""
    parts = [en.HERE_LINE.format(name=here.name, people=people(here.people))]
    if day is not None and here.arrives(day):
        parts.append(en.HERE_ARRIVES)
    elif day is not None and here.leaves(day):
        parts.append(en.HERE_LEAVES)
    if here.requested:
        parts.append(en.HERE_REQUESTED)
    parts += here.where
    if here.note:
        parts.append(f"“{here.note}”")
    return " · ".join(parts)


def headcount(stays: list[Here]) -> str:
    """ "4 people here +2 asking"."""
    confirmed = sum(h.people for h in stays if not h.requested)
    asking = sum(h.people for h in stays if h.requested)
    text = en.HERE_ONE if confirmed == 1 else en.HERE_N.format(n=confirmed)
    if asking:
        text += " " + en.HERE_ASKING.format(n=asking)
    return text


# --- the calendar ------------------------------------------------------------------


def calendar_days(db: Session, member: User, first: date, last: date) -> dict[date, list[DayLine]]:
    return {
        day: [
            DayLine(
                text=headcount(stays),
                details=tuple(describe(h, day) for h in stays),
                href=f"/calendar?view=week&day={day.isoformat()}&type=stays",
            )
        ]
        for day, stays in presence.by_day(db, first, last, member).items()
        if stays
    }


def phone_entries(db: Session, member: User, since: date) -> list[AllDayEntry]:
    """The member's own stays, requests included, as all-day entries."""
    out = []
    for booking in presence.mine(db, member, since):
        where = ", ".join(bookings.place_name(p) for p in booking.places)
        summary = en.ICS_STAY.format(where=where)
        if not booking.is_confirmed:
            summary += en.ICS_STAY_ASKING
        description = [booking.note] if booking.note else []
        description.append(en.ICS_STAY_BOOKED_IN)
        changed = max(
            t
            for t in (booking.created_at, booking.confirmed_at, booking.arrived_at, booking.left_at)
            if t is not None
        )
        out.append(
            AllDayEntry(
                uid=f"stay-{booking.id}",
                first=booking.arrives_on,
                last=booking.leaves_on,
                summary=summary,
                description="\n".join(description),
                changed=changed,
            )
        )
    return out


CALENDAR = CalendarSource(
    key="stays",
    label=en.HERE_FILTER,
    nothing=en.HERE_NOBODY_DAY,
    days=calendar_days,
    phone=phone_entries,
)


# --- the board ---------------------------------------------------------------------


def board_section(db: Session, member: User) -> PageSection:
    """Who is here today and who arrives next, for the board."""
    today = bookings.today(db)
    here = presence.by_day(db, today, today, member)[today]
    tomorrow = today + timedelta(days=1)
    ahead = presence.stays(db, tomorrow, today + timedelta(days=COMING_DAYS), member)
    coming = [h for h in ahead if h.first > today]
    return PageSection(
        "board_stays.html",
        {
            "today": today,
            "headcount": headcount(here) if here else None,
            "here": [describe(h, today) for h in here],
            "coming": [(h.first, describe(h)) for h in coming[:COMING_SHOWN]],
            "more": max(0, len(coming) - COMING_SHOWN),
        },
    )


# --- chat --------------------------------------------------------------------------


def chat_answer(db: Session, viewer: User | None, first: date, last: date) -> str:
    """Who is there from `first` to `last`, for the assistant: each stay once, then
    how many people each day."""
    stays = presence.stays(db, first, last, viewer)
    if not stays:
        return en.CHAT_HERE_NOBODY.format(first=first, last=last)
    lines = [en.CHAT_HERE_STAYS.format(first=first, last=last)]
    for h in stays:
        lines.append(
            en.CHAT_HERE_STAY.format(
                line=describe(h), days=en.HERE_FROM_TO.format(first=h.first, last=h.last)
            )
        )
    per_day = presence.by_day(db, first, last, viewer)
    counts = ", ".join(
        f"{en.HERE_ON_DAY.format(day=day)} {headcount(found)}"
        for day, found in per_day.items()
        if found
    )
    lines.append(en.CHAT_HERE_PER_DAY.format(days=counts))
    return "\n".join(lines)
