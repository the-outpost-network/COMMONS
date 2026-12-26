"""Bookings in the chat: what Bookings adds to the assistant (app/base/chat_parts.py).

Tools to see who is on the property when (app/bookings/presence.py decides what each
person may see; in a shared room only what every member may), one's own bookings and
what is free, to book, change and cancel a stay, and the checklists for arriving and
leaving with what the member ticked off, and their answer whether anyone else is still
there when they leave. In their own chat, the board sees the requests
waiting and confirms or declines them by number. Always as the member who is writing, through
`app.bookings.bookings` with the same checks as the web. The model gives days as
the member named them (app/base/days.py) and the place as one of the names `place_names`
lists, the only words the tool takes; code answers in its own words. A place that isn't
free books nothing: the answer says what is free instead.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from langchain_core.tools import BaseTool
from sqlalchemy.orm import Session

from app.base import days, members
from app.base.assistant_tools import tool
from app.base.chat_parts import ChatPart, Turn
from app.base.models import User
from app.bookings import bookings, checklists, finding, places, who_is_here
from app.bookings.finding import Option
from app.bookings.models import CHECKLISTS, MOST_PEOPLE, Booking, Space, Tent, Van
from app.bookings.permissions import BOOK, CONFIRM_BOOKINGS
from app.i18n import en

BOOKING_NUMBER = re.compile(r"#?(\d+)")
# Who is here: the longest time one question looks at.
MOST_DAYS_ASKED = 62


def _last_day(value: str, first: date, today: date) -> date:
    """The day a stay ends: after "friday", "sunday" is the one that follows it."""
    if days.is_weekday(value):
        return days.read_day(value, first + timedelta(days=1))
    return days.read_day(value, today)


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
    named = place_names(db, member)
    free_names = [name for name, place in named.items() if _first(options, place)]
    bring = [
        name
        for name, place in named.items()
        if place.brings and name not in free_names and not _owns(db, member, place.brings[0])
    ]
    if free_names:
        lines.append(en.CHAT_BOOK_FREE.format(days=when, people=_people(people)))
        lines += [f"- {name}" for name in free_names]
    else:
        lines.append(en.CHAT_BOOK_NOTHING_FREE.format(days=when, people=_people(people)))
        nearest = finding.nearest(db, member, arrives_on, leaves_on, people, without=without)
        if nearest:
            lines.append(en.CHAT_BOOK_NEAREST.format(days=days_text(*nearest)))
    if bring:
        lines.append(en.CHAT_BOOK_OWN_POSSIBLE)
        lines += [f"- {name}" for name in bring]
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


@dataclass(frozen=True)
class PlaceName:
    """What one name in the list of places means: which ways to sleep it fits, and
    whether it is the member's own tent or van, added the first time they bring one."""

    fits: Callable[[Option], bool]
    brings: tuple[str, Space] | None = None


def _space(option: Option) -> Space:
    first = option.places[0]
    return first.bed.space if first.bed else first.space


def _beds_in(space: Space) -> Callable[[Option], bool]:
    return lambda o: all(p.bed is not None and p.bed.space_id == space.id for p in o.places)


def _bed(bed_id: int) -> Callable[[Option], bool]:
    return lambda o: (
        len(o.places) == 1 and o.places[0].bed is not None and (o.places[0].bed.id == bed_id)
    )


def _tent(tent_id: int, space: Space) -> Callable[[Option], bool]:
    return lambda o: (
        o.places[0].tent is not None
        and o.places[0].tent.id == tent_id
        and (_space(o).id == space.id)
    )


def _own(kind: str, space: Space) -> Callable[[Option], bool]:
    def fits(o: Option) -> bool:
        sleeps_in = o.places[0].sleeps_in
        mine = (
            isinstance(sleeps_in, Van)
            if kind == "van"
            else (isinstance(sleeps_in, Tent) and sleeps_in.owner_id is not None)
        )
        return mine and _space(o).id == space.id

    return fits


def place_names(db: Session, member: User) -> dict[str, PlaceName]:
    """Every place the member can name, whether free or not: any bed in a room, each
    bed, each of our tents on each meadow, and their own tent or van there."""
    named: dict[str, PlaceName] = {}
    for beds in places.beds_by_space(db).values():
        beds = [b for b in beds if b.is_active and b.space.archived_at is None]
        if not beds:
            continue
        if len(beds) > 1:
            named[en.CHAT_PLACE_ANY_BED.format(space=beds[0].space.name)] = PlaceName(
                _beds_in(beds[0].space)
            )
        for bed in beds:
            named[en.BOOKING_IN_BED.format(bed=bed.name, space=bed.space.name)] = PlaceName(
                _bed(bed.id)
            )
    camping = places.camping_spaces(db)
    for tent in places.community_tents(db):
        if tent.is_active:
            for space in camping:
                if space.camping_spots:
                    named[en.BOOKING_IN_TENT.format(tent=tent.name, space=space.name)] = PlaceName(
                        _tent(tent.id, space)
                    )
    for space in camping:
        for kind, spots in (("tent", space.camping_spots), ("van", space.parking_spots)):
            if spots:
                named[en.CHAT_PLACE_OWN[kind].format(space=space.name)] = PlaceName(
                    _own(kind, space), (kind, space)
                )
    return named


def _first(options: list[Option], name: PlaceName) -> Option | None:
    return next((o for o in options if name.fits(o)), None)


def _owns(db: Session, member: User, kind: str) -> bool:
    return bool(places.own_tents(db, member) if kind == "tent" else places.own_vans(db, member))


def _add_own_if_needed(db: Session, member: User, name: PlaceName, people: int) -> None:
    """ "I'm coming in my own tent" with no tent of theirs known yet: add one, kept
    for next time and named so they recognise it."""
    if name.brings is None:
        return
    kind = name.brings[0]
    if _owns(db, member, kind):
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
    """The free way to sleep that the place's name means, or what to tell the member
    instead."""
    if not 1 <= people <= MOST_PEOPLE:
        return en.CHAT_BOOK_HOW_MANY
    name = place_names(db, member).get(place)
    if name is None:
        return en.CHAT_BOOK_WHERE + "\n" + free(db, member, arrives_on, leaves_on, people, without)
    _add_own_if_needed(db, member, name, people)
    options = finding.options(db, member, arrives_on, leaves_on, people, without=without)
    picked = _first(options, name)
    if picked is not None:
        return picked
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
        if place:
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


def pick_for_checklist(db: Session, member: User, which: str, today: date) -> Booking | str:
    """The stay a checklist is about: the one named, or the member's only stay that
    isn't over, or the one under way."""
    stays = [
        b
        for b in reversed(bookings.of_member(db, member))
        if b.holds_places and b.left_at is None and b.leaves_on >= today
    ]
    if not stays:
        return en.CHAT_BOOK_NONE
    number = BOOKING_NUMBER.fullmatch(which.strip())
    named = [b for b in stays if number and b.id == int(number.group(1))]
    if len(named) == 1:
        return named[0]
    begun = [b for b in stays if b.arrives_on <= today]
    if len(stays) == 1 or len(begun) == 1:
        return (begun or stays)[0]
    return en.CHAT_BOOK_WHICH_STAY.format(stays="\n".join(describe(b) for b in stays))


def tick_points(
    db: Session, member: User, booking: Booking, checklist: str, numbers: str, undo: bool
) -> str:
    found = {p.number: p for p in checklists.for_stay(db, booking, checklist)}
    picked = []
    for word in re.findall(r"\d+", numbers):
        if int(word) not in found:
            return en.CHECKLIST_NO_SUCH_POINT.format(number=word)
        picked.append(found[int(word)])
    if not picked:
        return checklists.text_for_stay(db, booking, checklist)
    checklists.tick(db, member, booking, [p.id for p in picked], undo=undo)
    db.commit()
    said = en.CHECKLIST_UNTICKED if undo else en.CHECKLIST_TICKED
    return said.format(points="; ".join(p.text for p in picked))


def waiting_requests(db: Session) -> str:
    found = [b for b in bookings.requests(db) if b.user_id is not None]
    if not found:
        return en.CHAT_REQUESTS_NONE
    lines = [
        en.CHAT_REQUEST_LINE.format(
            number=b.id,
            member=members.member_name(b.member),
            stay=bookings.stay_text(b),
            note=b.note or en.BOOKING_NO_NOTE,
        )
        for b in found
    ]
    return en.CHAT_REQUESTS.format(requests="\n".join(lines))


def pick_request(db: Session, which: str) -> Booking | str:
    number = BOOKING_NUMBER.fullmatch(which.strip())
    booking = bookings.get(db, int(number.group(1))) if number else None
    if booking is None or booking not in bookings.requests(db):
        return en.CHAT_REQUEST_WHICH.format(requests=waiting_requests(db))
    return booking


def answer_request(
    db: Session, actor: User, which: str, *, reason: str | None = None, now: datetime
) -> str:
    """Confirm the request numbered `which`, or decline it with `reason`."""
    picked = pick_request(db, which)
    if isinstance(picked, str):
        return picked
    try:
        if reason is None:
            bookings.confirm(db, actor, picked, now=now)
        else:
            bookings.decline(db, actor, picked, reason, now=now)
    except bookings.BookingError as e:
        db.rollback()
        return en.CHAT_BOOK_REFUSED.format(why=e)
    db.commit()
    done = en.CHAT_REQUEST_CONFIRMED if reason is None else en.CHAT_REQUEST_DECLINED
    return done.format(member=members.member_name(picked.member), stay=bookings.stay_text(picked))


def here(db: Session, viewer: User | None, first: str, last: str, today: date) -> str:
    try:
        a = days.read_day(first, today) if first.strip() else today
        b = (
            _last_day(last, a - timedelta(days=1), today)
            if last.strip()
            else a + timedelta(days=who_is_here.COMING_DAYS)
        )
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
                first: The first day to look at, as the member said it, e.g. "friday", \
"monday next week". A date as YYYY-MM-DD. Empty for today.
                last: The last day to look at, written the same way. Empty for two weeks after the \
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
                arrive: The day of arriving, as the member said it, e.g. "friday", \
"monday next week". A date as YYYY-MM-DD.
                leave: The day of leaving, written the same way. "Until the 10th" means leaving on \
the 10th.
                people: How many sleep there, the member included.
            """
            today = bookings.today(db, turn.now)
            try:
                a = days.read_day(arrive, today)
                l_ = _last_day(leave, a, today)
            except ValueError as e:
                return str(e)
            if l_ <= a:
                return en.BOOKING_LEAVE_BEFORE_ARRIVAL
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
                arrive: The day of arriving, as the member said it, e.g. "friday", \
"monday next week". A date as YYYY-MM-DD.
                leave: The day of leaving, written the same way. "Until the 10th" means leaving on \
the 10th. Three nights from the 11th means leaving on the 14th.
                people: How many come, the member included.
                place: Where they sleep. "Any bed in" a room when any of its beds \
will do. Empty unless the member said where.
                note: Words the member wrote for the board. Empty unless they wrote some.
                share: True if the member offers to share their place with others.
            """
            today = bookings.today(db, turn.now)
            try:
                a = days.read_day(arrive, today)
                l_ = _last_day(leave, a, today)
            except ValueError as e:
                return str(e)
            a, l_ = coming(a, l_, today)
            return book(db, member, a, l_, people, place, note, share)

        def change_stay(
            booking: str = "", arrive: str = "", leave: str = "", people: int = 0,
            place: str = "",
        ) -> str:  # fmt: skip
            """Change one of the member's stays (bookings): other days, more or fewer \
people, or another place. Leave out what stays the same.

            Args:
                booking: The stay's number such as "#12", if the member has several.
                arrive: The new day of arriving, as the member said it, e.g. "friday", \
"monday next week". A date as YYYY-MM-DD.
                leave: The new day of leaving, written the same way.
                people: The new number of people.
                place: The new place. Empty to keep it.
            """
            picked = pick_booking(db, member, booking)
            if isinstance(picked, str):
                return picked
            today = bookings.today(db, turn.now)
            try:
                a = days.read_day(arrive, today) if arrive.strip() else picked.arrives_on
                l_ = _last_day(leave, a, today) if leave.strip() else picked.leaves_on
            except ValueError as e:
                return str(e)
            a, l_ = coming(a, l_, today)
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
                day: The day they arrived, as the member said it, e.g. "friday", \
"monday next week". A date as YYYY-MM-DD. Empty for today.
                booking: The stay's number such as "#12", if the member has several.
            """
            today = bookings.today(db, turn.now)
            try:
                on = days.read_day(day, today, over=True) if day.strip() else today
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
                day: The day they left, as the member said it, e.g. "friday", \
"monday next week". A date as YYYY-MM-DD. Empty for today.
                booking: The stay's number such as "#12", if the member has several.
            """
            today = bookings.today(db, turn.now)
            try:
                on = days.read_day(day, today, over=True) if day.strip() else today
            except ValueError as e:
                return str(e)
            picked = pick_under_way(db, member, booking, today)
            if isinstance(picked, str):
                return picked
            return say_left(db, member, picked, on, turn.now)

        def checklist(which: str, booking: str = "") -> str:
            """The community's checklist for arriving or for leaving: what to do, only \
the points that apply to where the member sleeps, numbered, and which they ticked off.

            Args:
                which: "arriving" or "leaving".
                booking: The stay's number such as "#12", if the member has several.
            """
            picked = pick_for_checklist(db, member, booking, bookings.today(db, turn.now))
            if isinstance(picked, str):
                return picked
            return checklists.text_for_stay(db, picked, which)

        def tick_off(which: str, points: str, undo: bool = False, booking: str = "") -> str:
            """Tick points of a checklist off once the member says they did them, or \
untick them.

            Args:
                which: "arriving" or "leaving".
                points: The points' numbers as the checklist shows them, e.g. "1, 3".
                undo: True to untick them.
                booking: The stay's number such as "#12", if the member has several.
            """
            picked = pick_for_checklist(db, member, booking, bookings.today(db, turn.now))
            if isinstance(picked, str):
                return picked
            return tick_points(db, member, picked, which, points, undo)

        def who_stays(someone_stays: bool, booking: str = "") -> str:
            """Write down the member's answer whether anyone else is still on the \
property when they leave, as the leaving checklist asks. Only once they answered.

            Args:
                someone_stays: True if someone else is still there, False if nobody is.
                booking: The stay's number such as "#12", if the member has several.
            """
            picked = pick_for_checklist(db, member, booking, bookings.today(db, turn.now))
            if isinstance(picked, str):
                return picked
            checklists.say_who_stays(db, member, picked, someone_stays=someone_stays)
            db.commit()
            return (
                en.CHECKLIST_WHO_STAYS_SAID[someone_stays]
                + "\n"
                + checklists.text_for_stay(db, picked, "leaving")
            )

        def requests_waiting() -> str:
            """The stays members asked for that wait for the board to confirm or \
decline them, each with its number."""
            return waiting_requests(db)

        def confirm_request(booking: str) -> str:
            """Confirm a stay a member asked for; they are told. Only when this person \
said to confirm that stay.

            Args:
                booking: The request's number such as "#12", from requests_waiting.
            """
            return answer_request(db, member, booking, now=turn.now)

        def decline_request(booking: str, reason: str) -> str:
            """Decline a stay a member asked for; they are told why and the places are \
free again. Only when this person said to decline it, and why.

            Args:
                booking: The request's number such as "#12", from requests_waiting.
                reason: Why, in this person's words; the member reads it.
            """
            return answer_request(db, member, booking, reason=reason, now=turn.now)

        board = (
            [tool(requests_waiting), tool(confirm_request), tool(decline_request)]
            if turn.direct and member.may(CONFIRM_BOOKINGS)
            else []
        )
        named = {"place": ("", *place_names(db, member))}
        lists = {"which": CHECKLISTS}
        return [
            *board,
            tool(who_is_here),
            tool(my_stays),
            tool(free_places),
            tool(book_stay, choices=named),
            tool(change_stay, choices=named),
            tool(cancel_stay),
            tool(arrived),
            tool(left_the_property),
            tool(checklist, choices=lists),
            tool(tick_off, choices=lists),
            tool(who_stays),
        ]


CHAT = BookingsChat()
