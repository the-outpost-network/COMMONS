"""Bookings in the chat: what Bookings adds to the assistant (app/base/chat_parts.py).

Tools to see who is on the property when (app/bookings/presence.py decides what each
person may see; in a shared room only what every member may), one's own bookings and
what is free, and to book, change and cancel a stay, always as the member who is
writing, through `app.bookings.bookings` with the same checks as the web. The model
gives days as YYYY-MM-DD and the place in the member's words; code reads both and
answers in its own words. A place that isn't clear, or isn't free, books nothing: the
answer says what is free instead.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from langchain_core.tools import BaseTool
from sqlalchemy.orm import Session

from app.base import members
from app.base.assistant_tools import tool
from app.base.chat_parts import ChatPart, Turn
from app.base.models import User
from app.bookings import bookings, finding, places, who_is_here
from app.bookings.finding import Option
from app.bookings.models import MOST_PEOPLE, Booking, Tent, Van
from app.bookings.permissions import BOOK, CONFIRM_BOOKINGS
from app.i18n import en

BOOKING_NUMBER = re.compile(r"#?(\d+)")
# Who is here: the longest time one question looks at.
MOST_DAYS_ASKED = 62
_WORD = re.compile(r"[^\W_]+")
# Words that say the member brings it, as in "my own tent" or "with our van".
_OWN = {"my", "own", "our", "mine"}
# Words around a place's name: "a bed in the guest room".
_FILLER = {"a", "an", "the", "in", "on", "at", "with"}


def _day(value: str) -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ValueError(en.CHAT_BOOK_BAD_DAY.format(value=value)) from None


def coming(arrives_on: date, leaves_on: date, today: date) -> tuple[date, date]:
    """Days a member names for a stay. A stay is never over before it is booked, so
    "3 to 10 July", written in December, means next July."""
    if leaves_on > today:
        return arrives_on, leaves_on
    try:
        return arrives_on.replace(year=arrives_on.year + 1), leaves_on.replace(
            year=leaves_on.year + 1
        )
    except ValueError:  # 29 February
        return arrives_on, leaves_on


def days_text(arrives_on: date, leaves_on: date) -> str:
    nights = (leaves_on - arrives_on).days
    return en.CHAT_BOOK_DAYS.format(
        arrives=arrives_on,
        leaves=leaves_on,
        nights=en.BOOKINGS_ONE_NIGHT if nights == 1 else en.BOOKINGS_N_NIGHTS.format(n=nights),
    )


def _people(n: int) -> str:
    return en.BOOKINGS_ONE_PERSON if n == 1 else en.BOOKINGS_N_PEOPLE.format(n=n)


def _words(text: str) -> set[str]:
    return {w.casefold() for w in _WORD.findall(text)}


def describe(booking: Booking) -> str:
    if booking.cancelled_at is not None:
        state = en.BOOKING_STATE["cancelled"]
    elif booking.declined_at is not None:
        state = en.BOOKING_STATE_DECLINED.format(reason=booking.decline_reason or "")
    elif booking.confirmed_at is not None:
        state = en.BOOKING_STATE["confirmed"]
    else:
        state = en.BOOKING_STATE["requested"]
    where = ", ".join(bookings.place_name(p) for p in booking.places)
    note = en.CHAT_BOOK_NOTE.format(note=booking.note) if booking.note else ""
    return en.CHAT_BOOK_LINE.format(
        id=booking.id,
        days=days_text(booking.arrives_on, booking.leaves_on),
        people=_people(booking.people),
        where=where,
        state=state,
        note=note,
    )


def open_bookings(db: Session, member: User) -> list[Booking]:
    today = bookings.today(db)
    return [
        b
        for b in reversed(bookings.of_member(db, member))
        if b.holds_places and b.leaves_on > today and b.left_at is None
    ]


def mine(db: Session, member: User) -> str:
    found = open_bookings(db, member)
    if not found:
        return en.CHAT_BOOK_NONE
    return "\n".join(describe(b) for b in found)


def free(
    db: Session, member: User, arrives_on: date, leaves_on: date, people: int,
    without: Booking | None = None,
) -> str:  # fmt: skip
    """What is free, the nearest free days if nothing is, and what others share."""
    lines = []
    options = finding.options(db, member, arrives_on, leaves_on, people, without=without)
    when = days_text(arrives_on, leaves_on)
    if options:
        lines.append(en.CHAT_BOOK_FREE.format(days=when, people=_people(people)))
        lines += [f"- {o.label}" for o in options]
    else:
        lines.append(en.CHAT_BOOK_NOTHING_FREE.format(days=when, people=_people(people)))
        nearest = finding.nearest(db, member, arrives_on, leaves_on, people, without=without)
        if nearest:
            lines.append(en.CHAT_BOOK_NEAREST.format(days=days_text(*nearest)))
    if places.camping_spaces(db) and not places.own_tents(db, member):
        lines.append(en.CHAT_BOOK_OWN_POSSIBLE)
    for s in finding.shared(db, member, arrives_on, leaves_on):
        lines.append(
            en.CHAT_BOOK_SHARED.format(
                who=members.member_name(s.member),
                name=s.name,
                room=s.room,
                days=days_text(s.arrives_on, s.leaves_on),
            )
        )
    return "\n".join(lines)


def _brings(words: set[str]) -> str | None:
    """'tent' or 'van' if the words say the member brings one: "my own tent"."""
    for kind in ("tent", "van"):
        if kind in words and words & _OWN:
            return kind
    return None


def _pick(options: list[Option], place: str) -> list[Option]:
    """The options the member's words name: a bed, a room, a tent, their own tent or van."""
    said = _words(place)
    if not said:
        return []
    exact = [o for o in options if o.key == place.strip()]
    if exact:
        return exact
    kind = _brings(said)
    if kind is not None:
        found = [o for o in options if _is_own(o, kind)]
        rest = said - _OWN - {kind}
        narrowed = [o for o in found if rest & _words(o.label)]
        return narrowed or found
    return [o for o in options if _words(o.label) >= said - _FILLER]


def _each_named(options: list[Option], place: str) -> list[Option]:
    """ "Single bed 1 or Single bed 2 in the guest room": the options named in full."""
    said = _words(place)
    return [o for o in options if _words(o.label) - _FILLER <= said]


def _without_number(option: Option) -> str:
    return "".join(c for c in option.label if not c.isdigit())


def _alike(picked: list[Option], place: str) -> bool:
    """ "A single bed in the guest room" names Single bed 1 and Single bed 2: options
    that differ only by their number, and the member gave none of them or named each
    of them in full: any of them will do."""
    if len({_without_number(o) for o in picked}) != 1:
        return False
    said = _words(place)
    numbers = {w for w in said if w.isdigit()}
    return not numbers or all(_words(o.label) - _FILLER <= said for o in picked)


def _is_own(option: Option, kind: str) -> bool:
    """The option is the member's own tent, or their van."""
    sleeps_in = option.places[0].sleeps_in
    if kind == "van":
        return isinstance(sleeps_in, Van)
    return isinstance(sleeps_in, Tent) and sleeps_in.owner_id is not None


def _add_own_if_needed(db: Session, member: User, place: str, people: int) -> None:
    """ "I'm coming in my own tent" with no tent of theirs known yet: add one, kept
    for next time and named so they recognise it."""
    kind = _brings(_words(place))
    if kind is None or not places.camping_spaces(db):
        return
    have = places.own_tents(db, member) if kind == "tent" else places.own_vans(db, member)
    if have:
        return
    places.add_own(
        db,
        member,
        places.OwnSpec(kind=kind, name=en.CHAT_BOOK_OWN_NAME[kind], capacity=people),
    )


def _note(note: str | None) -> str | None:
    """The member's note; a model sometimes writes "None" for no note."""
    if note is None or note.strip().casefold() in {"", "none", "null"}:
        return None
    return note


def _stay(option: Option, arrives_on, leaves_on, note, share) -> bookings.Stay:
    return bookings.Stay(
        arrives_on,
        leaves_on,
        tuple(
            bookings.Place(
                p.people, bed=p.bed, space=p.space, tent=p.tent, van=p.van, open_to_share=share
            )
            for p in option.places
        ),
        _note(note),
    )


def _who_confirms(db: Session, member: User) -> str:
    if bookings.counts_at_once(db, member):
        return en.CHAT_BOOK_COUNTS
    names = [members.member_name(m) for m in members.who_may(db, CONFIRM_BOOKINGS)]
    return en.CHAT_BOOK_REQUEST.format(names=" or ".join(names) or en.BOOKING_THE_BOARD)


def _choose(
    db, member, arrives_on, leaves_on, people, place, without=None
) -> Option | str:  # fmt: skip
    """The one option the words name, or what to tell the member instead."""
    if not 1 <= people <= MOST_PEOPLE:
        return en.CHAT_BOOK_HOW_MANY
    if not place.strip():
        return en.CHAT_BOOK_WHERE + "\n" + free(db, member, arrives_on, leaves_on, people, without)
    options = finding.options(db, member, arrives_on, leaves_on, people, without=without)
    picked = _pick(options, place) or _each_named(options, place)
    if len(picked) == 1 or _alike(picked, place):
        return picked[0]
    if len(picked) > 1:
        return en.CHAT_BOOK_WHICH.format(options="\n".join(f"- {o.label}" for o in picked))
    return (
        en.CHAT_BOOK_NOT_FREE.format(place=place)
        + "\n"
        + free(db, member, arrives_on, leaves_on, people, without)
    )


def book(
    db: Session, member: User, arrives_on: date, leaves_on: date, people: int, place: str,
    note: str, share: bool,
) -> str:  # fmt: skip
    try:
        if leaves_on <= arrives_on:
            raise bookings.BookingError(en.BOOKING_LEAVE_BEFORE_ARRIVAL)
        _add_own_if_needed(db, member, place, people)
        picked = _choose(db, member, arrives_on, leaves_on, people, place)
        if isinstance(picked, str):
            db.rollback()
            return picked
        booking = bookings.book(db, member, _stay(picked, arrives_on, leaves_on, note, share))
    except (bookings.BookingError, places.PlacesError) as e:
        db.rollback()
        return en.CHAT_BOOK_REFUSED.format(why=e)
    db.commit()
    return en.CHAT_BOOKED.format(line=describe(booking), then=_who_confirms(db, member))


def pick_booking(db: Session, member: User, which: str) -> Booking | str:
    found = open_bookings(db, member)
    if not found:
        return en.CHAT_BOOK_NONE
    number = BOOKING_NUMBER.fullmatch(which.strip())
    if number:
        chosen = [b for b in found if b.id == int(number.group(1))]
        return chosen[0] if chosen else en.CHAT_BOOK_WHICH_STAY.format(stays=mine(db, member))
    if len(found) == 1:
        return found[0]
    return en.CHAT_BOOK_WHICH_STAY.format(stays=mine(db, member))


def change(
    db: Session, member: User, booking: Booking, arrives_on: date, leaves_on: date,
    people: int, place: str, note: str | None,
) -> str:  # fmt: skip
    try:
        if leaves_on <= arrives_on:
            raise bookings.BookingError(en.BOOKING_LEAVE_BEFORE_ARRIVAL)
        if place.strip():
            _add_own_if_needed(db, member, place, people)
            picked = _choose(db, member, arrives_on, leaves_on, people, place, booking)
        else:
            picked = _same_place(db, member, booking, arrives_on, leaves_on, people)
        if isinstance(picked, str):
            db.rollback()
            return picked
        share = any(p.open_to_share for p in booking.places)
        again = bookings.change(
            db, member, booking,
            _stay(picked, arrives_on, leaves_on, booking.note if note is None else note, share),
        )  # fmt: skip
    except (bookings.BookingError, places.PlacesError) as e:
        db.rollback()
        return en.CHAT_BOOK_REFUSED.format(why=e)
    db.commit()
    then = _who_confirms(db, member) if again else ""
    return en.CHAT_BOOK_CHANGED.format(line=describe(booking), then=then).strip()


def _same_place(db, member, booking, arrives_on, leaves_on, people) -> Option | str:
    """The booking's own place for the new days and people, if it is still free then."""
    keys = {
        (p.bed_id, p.tent_id, p.van_id, p.space_id if p.bed_id is None else None)
        for p in booking.places
    }
    for option in finding.options(db, member, arrives_on, leaves_on, people, without=booking):
        have = {
            (
                p.bed.id if p.bed else None,
                p.tent.id if p.tent else None,
                p.van.id if p.van else None,
                p.space.id if p.space else None,
            )
            for p in option.places
        }
        if have <= keys:
            return option
    where = ", ".join(bookings.place_name(p) for p in booking.places)
    return (
        en.CHAT_BOOK_NOT_FREE.format(place=where)
        + "\n"
        + free(db, member, arrives_on, leaves_on, people, booking)
    )


def under_way(db: Session, member: User, today: date) -> list[Booking]:
    """The stays the member can say they arrived at or left: begun or beginning
    tomorrow, and not ended more than a day ago."""
    return [
        b
        for b in reversed(bookings.of_member(db, member))
        if b.holds_places
        and b.left_at is None
        and b.arrives_on <= today + timedelta(days=1)
        and b.leaves_on >= today - timedelta(days=1)
    ]


def pick_under_way(db: Session, member: User, which: str, today: date) -> Booking | str:
    found = under_way(db, member, today)
    if not found:
        return en.CHAT_BOOK_NONE_NOW
    number = BOOKING_NUMBER.fullmatch(which.strip())
    named = [b for b in found if number and b.id == int(number.group(1))]
    if len(named) == 1:
        return named[0]
    if len(found) == 1:
        return found[0]
    return en.CHAT_BOOK_WHICH_STAY.format(stays="\n".join(describe(b) for b in found))


def say_arrived(db: Session, member: User, booking: Booking, day: date, now: datetime) -> str:
    try:
        bookings.arrive(db, member, booking, day, now=now)
    except bookings.BookingError as e:
        db.rollback()
        return en.CHAT_BOOK_REFUSED.format(why=e)
    db.commit()
    return en.CHAT_BOOK_ARRIVED.format(
        day=day, days=days_text(booking.arrives_on, booking.leaves_on)
    )


def say_left(db: Session, member: User, booking: Booking, day: date, now: datetime) -> str:
    try:
        bookings.leave(db, member, booking, day, now=now)
    except bookings.BookingError as e:
        db.rollback()
        return en.CHAT_BOOK_REFUSED.format(why=e)
    db.commit()
    return en.CHAT_BOOK_LEFT.format(day=day, days=days_text(booking.arrives_on, booking.leaves_on))


def cancel(db: Session, member: User, booking: Booking) -> str:
    try:
        bookings.cancel(db, member, booking)
    except bookings.BookingError as e:
        db.rollback()
        return en.CHAT_BOOK_REFUSED.format(why=e)
    db.commit()
    return en.CHAT_BOOK_CANCELLED.format(days=days_text(booking.arrives_on, booking.leaves_on))


def here(db: Session, viewer: User | None, first: str, last: str, today: date) -> str:
    try:
        a = _day(first) if first.strip() else today
        b = _day(last) if last.strip() else a + timedelta(days=who_is_here.COMING_DAYS)
    except ValueError as e:
        return str(e)
    if b < a:
        a, b = b, a
    if (b - a).days > MOST_DAYS_ASKED:
        return en.CHAT_HERE_TOO_LONG.format(n=MOST_DAYS_ASKED)
    return who_is_here.chat_answer(db, viewer, a, b)


class BookingsChat(ChatPart):
    # After the rentals' tools: "book the van" is a rental.
    position = 35

    def tools(self, db: Session, turn: Turn) -> list[BaseTool]:
        member = turn.member
        if member is None:
            return []
        if not (places.beds_by_space(db) or places.camping_spaces(db)):
            return []
        # In a shared room everyone reads the answer: only what every member may see.
        viewer = member if turn.direct else None

        def who_is_here(first: str = "", last: str = "") -> str:
            """Who stays on the property on which days, and how many people each day. \
Without days: today and the next two weeks.

            Args:
                first: The first day to look at, YYYY-MM-DD. Empty for today.
                last: The last day to look at, YYYY-MM-DD. Empty for two weeks after the \
first day. The same as first for one day.
            """
            return here(db, viewer, first, last, bookings.today(db, turn.now))

        if not member.may(BOOK):
            return [tool(who_is_here)]

        def my_stays() -> str:
            """The member's own stays (bookings) on the property that aren't over: days, \
people, where they sleep, whether confirmed, and each one's number."""
            return mine(db, member)

        def free_places(arrive: str, leave: str, people: int = 1) -> str:
            """Where someone can sleep on the property on these days: beds, our tents and \
room for one's own tent or van. If nothing is free, the nearest free days.

            Args:
                arrive: The day of arriving, YYYY-MM-DD.
                leave: The day of leaving, YYYY-MM-DD. "Until the 10th" means leaving on \
the 10th.
                people: How many sleep there, the member included.
            """
            try:
                a, l_ = _day(arrive), _day(leave)
            except ValueError as e:
                return str(e)
            if l_ <= a:
                return en.BOOKING_LEAVE_BEFORE_ARRIVAL
            today = bookings.today(db, turn.now)
            a, l_ = coming(a, l_, today)
            if a < today:
                return en.CHAT_BOOK_OVER.format(days=days_text(a, l_))
            return free(db, member, a, l_, people)

        def book_stay(
            arrive: str, leave: str, people: int = 1, place: str = "", note: str = "",
            share: bool = False,
        ) -> str:  # fmt: skip
            """Book the member's stay on the property: the nights they sleep here and \
where, in a bed, one of our tents, or their own tent or van. Staying overnight, never \
renting a vehicle or tool. Without a place, or if it isn't free, nothing is booked and \
the answer says what is free.

            Args:
                arrive: The day of arriving, YYYY-MM-DD.
                leave: The day of leaving, YYYY-MM-DD. "Until the 10th" means leaving on \
the 10th. Three nights from the 11th means leaving on the 14th.
                people: How many come, the member included.
                place: Where they sleep, in the member's own words: a room, a bed, one \
of our tents, or their own tent or van. Empty unless the member said where.
                note: Words the member wrote for the board. Empty unless they wrote some.
                share: True if the member offers to share their place with others.
            """
            try:
                a, l_ = _day(arrive), _day(leave)
            except ValueError as e:
                return str(e)
            a, l_ = coming(a, l_, bookings.today(db, turn.now))
            return book(db, member, a, l_, people, place, note, share)

        def change_stay(
            booking: str = "", arrive: str = "", leave: str = "", people: int = 0,
            place: str = "",
        ) -> str:  # fmt: skip
            """Change one of the member's stays (bookings): other days, more or fewer \
people, or another place. Leave out what stays the same.

            Args:
                booking: The stay's number such as "#12", if the member has several.
                arrive: The new day of arriving, YYYY-MM-DD.
                leave: The new day of leaving, YYYY-MM-DD.
                people: The new number of people.
                place: The new place, in the member's words.
            """
            picked = pick_booking(db, member, booking)
            if isinstance(picked, str):
                return picked
            try:
                a = _day(arrive) if arrive.strip() else picked.arrives_on
                l_ = _day(leave) if leave.strip() else picked.leaves_on
            except ValueError as e:
                return str(e)
            a, l_ = coming(a, l_, bookings.today(db, turn.now))
            return change(db, member, picked, a, l_, people or picked.people, place, None)

        def cancel_stay(booking: str = "") -> str:
            """Cancel one of the member's stays (bookings); the place is free for others \
at once.

            Args:
                booking: The stay's number such as "#12", if the member has several.
            """
            picked = pick_booking(db, member, booking)
            if isinstance(picked, str):
                return picked
            return cancel(db, member, picked)

        def arrived(day: str = "", booking: str = "") -> str:
            """Write down that the member is on the property now: they arrived for their \
stay, today or on an earlier day. Only once they are there.

            Args:
                day: The day they arrived, YYYY-MM-DD. Empty for today.
                booking: The stay's number such as "#12", if the member has several.
            """
            today = bookings.today(db, turn.now)
            try:
                on = _day(day) if day.strip() else today
            except ValueError as e:
                return str(e)
            picked = pick_under_way(db, member, booking, today)
            if isinstance(picked, str):
                return picked
            return say_arrived(db, member, picked, on, turn.now)

        def left_the_property(day: str = "", booking: str = "") -> str:
            """Write down that the member is no longer on the property: they left at the \
end of their stay, or earlier. Only once they have gone.

            Args:
                day: The day they left, YYYY-MM-DD. Empty for today.
                booking: The stay's number such as "#12", if the member has several.
            """
            today = bookings.today(db, turn.now)
            try:
                on = _day(day) if day.strip() else today
            except ValueError as e:
                return str(e)
            picked = pick_under_way(db, member, booking, today)
            if isinstance(picked, str):
                return picked
            return say_left(db, member, picked, on, turn.now)

        return [
            tool(who_is_here),
            tool(my_stays),
            tool(free_places),
            tool(book_stay),
            tool(change_stay),
            tool(cancel_stay),
            tool(arrived),
            tool(left_the_property),
        ]


CHAT = BookingsChat()
