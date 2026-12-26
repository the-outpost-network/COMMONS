"""Rentals in the chat: what Rentals adds to the assistant (app/base/chat_parts.py).

Tools to see what can be rented and who has it, to rent, and to change or end one's
own rentals, always as the member who is writing. Renting a thing that is taken rents
nothing and says when it is free, so there is no separate tool to check a time first.
"""

from __future__ import annotations

import re

from langchain_core.tools import BaseTool
from sqlalchemy.orm import Session

from app.base import community
from app.base.assistant_tools import tool
from app.base.chat_parts import ChatPart, Turn
from app.i18n import en
from app.rentals import chat_rental, rentables
from app.rentals.chat_rental import read_span, read_time, thing_named
from app.rentals.models import Rental

# A rental is named by its number when the member has several of one thing.
RENTAL_NUMBER = re.compile(r"#?(\d+)")


class RentalsChat(ChatPart):
    position = 30

    def tools(self, db: Session, turn: Turn) -> list[BaseTool]:
        things = rentables.list_active(db)
        if not things:
            return []
        member, now = turn.member, turn.now
        # Rentals are shown and typed in the community's time zone, like on the web.
        tz = community.timezone(db)

        def things_to_rent() -> str:
            """All things members can rent (vehicles and tools), where they are kept, \
who has them now and who has them next."""
            return chat_rental.listing(db, now, tz)

        def my_rentals() -> str:
            """The member's own rentals that aren't over, with their numbers."""
            return chat_rental.mine(db, member, now, tz)

        def rent(
            thing: str, start: str, until: str = "", note: str = "", destination: str = ""
        ) -> str:
            """Rent (book) a vehicle or tool for the member, now or later, for some \
hours or days. It is rented at once, in the member's name. If the thing is taken \
then, nothing is rented and the answer says when it is free.

            Args:
                thing: The thing's name, e.g. "saw".
                start: From when: "now", or the day as the member said it and the time, e.g. \
"friday 18:00", "monday next week 09:00". A date as YYYY-MM-DD HH:MM.
                until: Until when, written the same way. Empty if the member gave no end.
                note: What it is for, in the member's own words, if they said it.
                destination: Where the member drives to, for a vehicle, if they said it.
            """
            found = thing_named(db, thing)
            if isinstance(found, str):
                return found
            try:
                span = read_span(start, until or None, now, tz)
            except ValueError as e:
                return str(e)
            return chat_rental.rent(db, member, found, span, note or None, destination or None, now)

        def change_rental(thing: str, until: str) -> str:
            """Change until when the member has one of their rentals.

            Args:
                thing: The rented thing's name, or the rental's number such as "#12" if the
                    member has several of it.
                until: The new end: the day as the member said it and the time, e.g. \
"friday 18:00". A date as YYYY-MM-DD HH:MM.
            """
            picked = self._pick(db, turn, thing)
            if isinstance(picked, str):
                return picked
            try:
                ends_at = read_time(until, tz, now, after=max(now, picked.starts_at))
            except ValueError as e:
                return str(e)
            return chat_rental.change_end(db, member, picked, ends_at, now)

        def end_rental(thing: str) -> str:
            """End one of the member's rentals: they brought the thing back, or they no \
longer need a rental that hasn't started. Either way the thing is free for others.

            Args:
                thing: The thing's name, or the rental's number such as "#12" if the member
                    has several of it.
            """
            picked = self._pick(db, turn, thing)
            if isinstance(picked, str):
                return picked
            if picked.starts_at <= now:
                return chat_rental.give_back(db, member, picked, now)
            return chat_rental.cancel(db, member, picked, now)

        renting = tool(rent)
        renting.description += " " + en.CHAT_RENT_THINGS.format(
            things=", ".join(t.name for t in things)
        )
        return [
            tool(things_to_rent),
            tool(my_rentals),
            renting,
            tool(change_rental),
            tool(end_rental),
        ]

    @staticmethod
    def _pick(db: Session, turn: Turn, thing: str) -> Rental | str:
        number = RENTAL_NUMBER.fullmatch(thing.strip())
        return chat_rental.pick(
            db,
            turn.member,
            thing,
            int(number.group(1)) if number else None,
            chat_rental.open_rentals(db, turn.member, turn.now),
            en.CHAT_RENT_NO_RENTAL,
        )

    def look_up(self, db: Session, turn: Turn, words: str) -> list[str]:
        return [
            chat_rental.about(db, thing, turn.now, community.timezone(db))
            for thing in chat_rental.find_things(db, words)
        ]


CHAT = RentalsChat()
