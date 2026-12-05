"""Rentals in the chat: what Rentals adds to the assistant (app/base/chat_parts.py).

Booking, changing, giving back and cancelling, always as the sender; a booking
the model had to guess at is offered first ("Shall I book ...?"). The current
state says who has what and what is booked.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base import members
from app.base.assistant_tools import NUMBER, Tool, one_of, optional, text
from app.base.chat_outcome import Outcome
from app.base.chat_parts import ChatPart, StateLines, Turn
from app.base.chat_text import clipped
from app.base.models import Member
from app.base.textfmt import when_range
from app.i18n import en
from app.rentals import bookables, chat_booking
from app.rentals import rentals as cal
from app.rentals.chat_booking import BookingRequest, Pending

# Tool or rule -> chat_booking action.
BOOKING_INTENTS = {
    "book": "book",
    "check_availability": "availability",
    "my_bookings": "mine",
    "list_bookables": "list",
    "return_item": "return",
    "cancel_booking": "cancel",
    "change_booking": "change",
}
BOOKINGS_AHEAD = timedelta(days=14)
BOOKINGS_PER_THING = 4


def tools(things: Sequence[str]) -> list[Tool]:
    if not things:
        return []
    thing = {"bookable": one_of(things)}
    return [
        Tool(
            "book",
            "Reserve or take a thing for the member.",
            {**thing, "note": optional(text(140)), "destination": optional(text(100))},
        ),
        Tool("change_booking", "Change until when the member has a thing.", thing),
        Tool("return_item", "Note that the member brought a thing back.", thing),
        Tool(
            "cancel_booking",
            "Cancel one of the member's bookings.",
            {**thing, "booking_ref": optional(NUMBER)},
        ),
    ]


def booking_request_from_model(data: dict[str, Any]) -> BookingRequest:
    ref = data.get("booking_ref")
    if isinstance(ref, bool) or not isinstance(ref, int):
        ref = None
    return BookingRequest(
        BOOKING_INTENTS[data["tool"]],
        thing=clipped(data.get("bookable"), 60),
        note=clipped(data.get("note"), 140),
        destination=clipped(data.get("destination"), 100),
        booking_ref=ref,
        from_model=True,
    )


def _things(db: Session, now: datetime, tz: ZoneInfo) -> str:
    """Who has what and what is booked; everything else on one line."""
    lines, free = [], []
    for thing in bookables.list_active(db):
        where = f", kept in {thing.location}" if thing.location else ""
        about = f"{thing.name} ({thing.type}{where})"
        holders = cal.who_has(db, thing, now)
        ahead = [
            b for b in cal.overlapping(db, thing, now, now + BOOKINGS_AHEAD) if b.starts_at > now
        ]
        if not holders and not ahead:
            free.append(about)
            continue
        has = "; ".join(
            f"{members.member_name(b.member)} has it, {when_range(b.starts_at, b.ends_at, tz)}"
            for b in holders
        )
        line = f"- {about}: {has or 'free now'}"
        if ahead:
            line += ". Coming up: " + "; ".join(
                f"{when_range(b.starts_at, b.ends_at, tz)} by {members.member_name(b.member)}"
                for b in ahead[:BOOKINGS_PER_THING]
            )
        lines.append(line)
    if free:
        lines.append(en.STATE_FREE.format(names=", ".join(free)))
    return "\n".join(lines) or en.CHAT_BOOK_NOTHING_CONFIGURED


def _earlier(turn: Turn) -> list[str]:
    """The member's earlier messages, newest first."""
    return [t["content"] for t in reversed(turn.chat.earlier) if t.get("role") == "user"]


class RentalsChat(ChatPart):
    position = 30

    def tools(self, db: Session, now: datetime) -> list[Tool]:
        return tools([t.name for t in bookables.list_active(db)])

    def carry_out(
        self, db: Session, turn: Turn, step: dict[str, Any], offer: Any
    ) -> Outcome | None:
        if step["tool"] not in BOOKING_INTENTS:
            return None
        chat = turn.chat
        request = booking_request_from_model(step)
        last = chat.earlier[-1] if chat.earlier else {}
        if last.get("role") == "assistant":
            request = replace(request, last_reply=last["content"])
        outcome = chat_booking.handle(db, turn.member, request, chat.text, turn.now, _earlier(turn))
        outcome.misread = not chat_booking.mentioned(db, request, chat.transcript())
        return outcome

    def misread_tools(self, tool: str) -> frozenset[str]:
        return frozenset(BOOKING_INTENTS) if tool in BOOKING_INTENTS else frozenset({tool})

    def without_model(self, db: Session, turn: Turn) -> Outcome | None:
        request = chat_booking.parse_rule(db, turn.chat.text)
        if request is None:
            return None
        return chat_booking.handle(
            db, turn.member, request, turn.chat.text, turn.now, _earlier(turn)
        )

    def accept(self, db: Session, turn: Turn, offer: Any, *, by_model: bool) -> Outcome | None:
        if not isinstance(offer, Pending):
            return None
        return chat_booking.confirm(db, turn.member, offer, turn.now)

    def declined(self, offer: Any) -> str | None:
        return en.CHAT_BOOK_DECLINED if isinstance(offer, Pending) else None

    def names_in_use(self, db: Session, now: datetime, without: frozenset[str]) -> list[str]:
        if "book" in without:
            return []
        return [f"- {t.name} ({t.type})" for t in bookables.list_active(db)]

    def state(self, db: Session, member: Member, now: datetime, tz: ZoneInfo) -> list[StateLines]:
        own = chat_booking.own_lines(db, member, now, tz)
        return [
            StateLines(10, en.STATE_THINGS, _things(db, now, tz)),
            StateLines(70, en.STATE_BOOKINGS, "\n".join(own) or en.STATE_NO_BOOKINGS),
        ]


CHAT = RentalsChat()
