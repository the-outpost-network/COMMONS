"""Rentals in the chat: what Rentals adds to the assistant (app/base/chat_parts.py).

Rental, changing, giving back and cancelling, always as the sender; a rental
the model had to guess at is offered first ("Shall I rent ...?"). The current
state says who has what, who had it last, and what is rented.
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
from app.base.models import User
from app.base.textfmt import when_range
from app.i18n import en
from app.rentals import chat_rental, rentables
from app.rentals import rentals as cal
from app.rentals.chat_rental import Pending, RentalRequest

# Tool or rule -> chat_rental action.
RENTAL_INTENTS = {
    "rent": "rent",
    "check_availability": "availability",
    "my_rentals": "mine",
    "list_rentables": "list",
    "return_item": "return",
    "cancel_rental": "cancel",
    "change_rental": "change",
}
RENTALS_AHEAD = timedelta(days=14)
RENTALS_PER_THING = 4


def tools(things: Sequence[str]) -> list[Tool]:
    if not things:
        return []
    thing = {"rentable": one_of(things)}
    return [
        Tool(
            "rent",
            "Reserve or take a thing for the member.",
            {**thing, "note": optional(text(140)), "destination": optional(text(100))},
        ),
        Tool("change_rental", "Change until when the member has a thing.", thing),
        Tool("return_item", "Note that the member brought a thing back.", thing),
        Tool(
            "cancel_rental",
            "Cancel one of the member's rentals.",
            {**thing, "rental_ref": optional(NUMBER)},
        ),
    ]


def rental_request_from_model(data: dict[str, Any]) -> RentalRequest:
    ref = data.get("rental_ref")
    if isinstance(ref, bool) or not isinstance(ref, int):
        ref = None
    return RentalRequest(
        RENTAL_INTENTS[data["tool"]],
        thing=clipped(data.get("rentable"), 60),
        note=clipped(data.get("note"), 140),
        destination=clipped(data.get("destination"), 100),
        rental_ref=ref,
        from_model=True,
    )


def _things(db: Session, now: datetime, tz: ZoneInfo) -> str:
    """Who has what, who had it last, and what is rented; everything else on one line."""
    lines, free = [], []
    for thing in rentables.list_active(db):
        where = f", kept in {thing.location}" if thing.location else ""
        holders = cal.who_has(db, thing, now)
        had_last = None if holders else cal.last_holder(db, thing, now)
        if had_last is not None:
            until = when_range(had_last.blocks_until, None, tz).removeprefix("from ")
            where += f", last with {members.member_name(had_last.member)} until {until}"
        about = f"{thing.name} ({thing.type}{where})"
        ahead = [
            b for b in cal.overlapping(db, thing, now, now + RENTALS_AHEAD) if b.starts_at > now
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
                for b in ahead[:RENTALS_PER_THING]
            )
        lines.append(line)
    if free:
        lines.append(en.STATE_FREE.format(names=", ".join(free)))
    return "\n".join(lines) or en.CHAT_RENT_NOTHING_CONFIGURED


def _earlier(turn: Turn) -> list[str]:
    """The member's earlier messages, newest first."""
    return [t["content"] for t in reversed(turn.chat.earlier) if t.get("role") == "user"]


class RentalsChat(ChatPart):
    position = 30

    def tools(self, db: Session, now: datetime) -> list[Tool]:
        return tools([t.name for t in rentables.list_active(db)])

    def carry_out(
        self, db: Session, turn: Turn, step: dict[str, Any], offer: Any
    ) -> Outcome | None:
        if step["tool"] not in RENTAL_INTENTS:
            return None
        chat = turn.chat
        request = rental_request_from_model(step)
        last = chat.earlier[-1] if chat.earlier else {}
        if last.get("role") == "assistant":
            request = replace(request, last_reply=last["content"])
        outcome = chat_rental.handle(db, turn.member, request, chat.text, turn.now, _earlier(turn))
        outcome.misread = not chat_rental.mentioned(db, request, chat.transcript())
        return outcome

    def misread_tools(self, tool: str) -> frozenset[str]:
        return frozenset(RENTAL_INTENTS) if tool in RENTAL_INTENTS else frozenset({tool})

    def without_model(self, db: Session, turn: Turn) -> Outcome | None:
        request = chat_rental.parse_rule(db, turn.chat.text)
        if request is None:
            return None
        return chat_rental.handle(
            db, turn.member, request, turn.chat.text, turn.now, _earlier(turn)
        )

    def accept(self, db: Session, turn: Turn, offer: Any, *, by_model: bool) -> Outcome | None:
        if not isinstance(offer, Pending):
            return None
        return chat_rental.confirm(db, turn.member, offer, turn.now)

    def declined(self, offer: Any) -> str | None:
        return en.CHAT_RENT_DECLINED if isinstance(offer, Pending) else None

    def names_in_use(self, db: Session, now: datetime, without: frozenset[str]) -> list[str]:
        if "rent" in without:
            return []
        return [f"- {t.name} ({t.type})" for t in rentables.list_active(db)]

    def state(self, db: Session, member: User, now: datetime, tz: ZoneInfo) -> list[StateLines]:
        own = chat_rental.own_lines(db, member, now, tz)
        return [
            StateLines(10, en.STATE_THINGS, _things(db, now, tz)),
            StateLines(70, en.STATE_RENTALS, "\n".join(own) or en.STATE_NO_RENTALS),
        ]


CHAT = RentalsChat()
