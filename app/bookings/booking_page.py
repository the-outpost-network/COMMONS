"""Booking a stay on the web: /bookings*. For every signed-in member.

The member picks the days and how many they are, then one of the places that are
free on every night (`app.bookings.finding`), and sends the booking. Their bookings
are listed with their state, and can be changed and cancelled. Everything goes
through `app.bookings.bookings` as the signed-in member, with the same checks as
the chat. Every POST needs the CSRF token and redirects afterwards, so reloading
never books twice.
"""

from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import ValidationError

from app.base import community, members
from app.base.auth import DB, CsrfChecked, CurrentSession, SignedIn
from app.base.models import User
from app.bookings import bookings, checklists, finding, places
from app.bookings.models import MOST_PEOPLE, Booking
from app.bookings.permissions import BOOK_FOR_OTHERS, CONFIRM_BOOKINGS
from app.i18n import en

router = APIRouter(prefix="/bookings")
HOME = "/bookings"
PLANNING = "/planning"
TEXT_MAX = 300


def _render(request: Request, current: CurrentSession, template: str, status=200, **context):
    return request.app.state.templates.TemplateResponse(
        request,
        template,
        {
            "current": current,
            "nav": "bookings",
            "who": members.member_name,
            "count": counted,
            **context,
        },
        status_code=status,
    )


def counted(n: int, one: str, many: str) -> str:
    """ "1 night", "3 nights"."""
    return one if n == 1 else many.format(n=n)


def as_sentence(message: str) -> str:
    return message[:1].upper() + message[1:] + ("" if message.endswith(".") else ".")


def _day(raw: str | None) -> date | None:
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        return None


def _people(raw: str | None) -> int | None:
    raw = (raw or "").strip()
    if not raw.isdigit():
        return None
    people = int(raw)
    return people if 1 <= people <= MOST_PEOPLE else None


def _booking(db: DB, booking_id: int, member: User) -> Booking:
    """The member's own booking; someone else's is refused here."""
    booking = bookings.get(db, booking_id)
    if booking is None:
        raise HTTPException(status_code=404)
    if booking.user_id != member.id:
        raise HTTPException(status_code=403, detail=as_sentence(en.BOOKING_ONLY_YOURS))
    return booking


def for_whom(db: DB, current: CurrentSession, raw: str | None) -> User:
    """The member a stay is booked for: the signed-in one, or with the right to,
    another active member."""
    raw = (raw or "").strip()
    if not raw or raw == str(current.member.id):
        return current.member
    if not current.member.may(BOOK_FOR_OTHERS):
        raise HTTPException(status_code=403, detail=as_sentence(en.BOOKING_NOT_FOR_OTHERS))
    member = members.get(db, int(raw)) if raw.isdigit() else None
    if member is None or not member.is_active:
        raise HTTPException(status_code=404)
    return member


def _state(booking: Booking) -> tuple[str, str]:
    if booking.cancelled_at is not None:
        return "cancelled", en.BOOKING_STATE["cancelled"]
    if booking.declined_at is not None:
        return "declined", en.BOOKING_STATE_DECLINED.format(reason=booking.decline_reason or "")
    if booking.confirmed_at is not None:
        return "confirmed", en.BOOKING_STATE["confirmed"]
    return "requested", en.BOOKING_STATE["requested"]


def where(booking: Booking) -> str:
    """Where a booking's people sleep, in a few words: "Bunk 1 in the Guest room"."""
    return ", ".join(bookings.place_name(p) for p in booking.places)


def _who_confirms(db, actor) -> str:
    if bookings.counts_at_once(db, actor):
        return en.BOOKING_COUNTS_AT_ONCE
    names = [members.member_name(m) for m in members.who_may(db, CONFIRM_BOOKINGS)]
    return en.BOOKING_NEEDS_CONFIRMING.format(names=", ".join(names) or en.BOOKING_THE_BOARD)


# --- my bookings -----------------------------------------------------------------


@router.get("")
def my_bookings(request: Request, db: DB, current: SignedIn, done: str | None = None) -> Response:
    """The member's bookings with their state, and where to start a new one."""
    today = bookings.today(db)
    mine = bookings.of_member(db, current.member)
    rows = [
        {
            "b": b,
            "state": _state(b),
            "where": where(b),
            "nights": (b.leaves_on - b.arrives_on).days,
            "open": b.holds_places and b.leaves_on > today and b.left_at is None,
            "can_arrive": b.holds_places
            and b.arrived_at is None
            and b.left_at is None
            and b.arrives_on <= today < b.leaves_on,
            "can_leave": b.holds_places
            and b.left_at is None
            and b.arrives_on <= today <= b.leaves_on,
            "arrived": b.arrived_at and bookings.arrived_on(db, b),
            "left": b.left_at and b.left_at.astimezone(community.timezone(db)).date(),
        }
        for b in mine
    ]
    return _render(
        request,
        current,
        "bookings.html",
        checklist_stay=_checklist_stay(db, mine, today),
        coming=[r for r in rows if r["b"].leaves_on > today],
        past=[r for r in rows if r["b"].leaves_on <= today][:10],
        form={"arrives": "", "leaves": "", "people": "1"},
        today=today,
        done=en.BOOKING_DONE.get(done or ""),
        waiting=len(bookings.requests(db)) if current.member.may(CONFIRM_BOOKINGS) else None,
    )


def _checklist_stay(db: DB, mine: list[Booking], today: date) -> dict | None:
    """The member's next or current stay with the checklists that apply to it: for
    arriving until they said they are here, for leaving once the stay has begun."""
    stays = [b for b in mine if b.holds_places and b.left_at is None and b.leaves_on >= today]
    if not stays:
        return None
    b = min(stays, key=lambda s: s.arrives_on)
    begun = b.arrived_at is not None or b.arrives_on <= today
    lists = [
        (c, checklists.for_stay(db, b, c))
        for c in (("arriving",) if b.arrived_at is None else ()) + (("leaving",) if begun else ())
    ]
    asks = begun and checklists.asks_who_stays(db, b)
    lists = [(c, found) for c, found in lists if found or (c == "leaving" and asks)]
    if not lists:
        return None
    return {"b": b, "lists": lists, "asks_who_stays": asks}


@router.post("/{booking_id}/checklist/{point_id}")
async def tick(request: Request, db: DB, current: CsrfChecked, booking_id: int, point_id: int):
    """Tick a point of one's own stay off, or untick it."""
    booking = _booking(db, booking_id, current.member)
    if checklists.get(db, point_id) is None:
        raise HTTPException(status_code=404)
    undo = (await request.form()).get("undo") == "yes"
    checklists.tick(db, current.member, booking, [point_id], undo=undo)
    db.commit()
    return RedirectResponse(f"{HOME}#checklist", status_code=303)


@router.post("/{booking_id}/who-stays")
async def who_stays(request: Request, db: DB, current: CsrfChecked, booking_id: int):
    """The member's answer whether anyone else is still there when they leave."""
    booking = _booking(db, booking_id, current.member)
    answer = (await request.form()).get("someone_stays")
    said = {"yes": True, "no": False, "": None}
    if answer not in said:
        raise HTTPException(status_code=400)
    checklists.say_who_stays(db, current.member, booking, someone_stays=said[answer])
    db.commit()
    return RedirectResponse(f"{HOME}#checklist", status_code=303)


# --- choosing a place --------------------------------------------------------------


def _choose(
    request, db, current, *, arrives, leaves, people, booking=None, error=None, status=200,
    note=None, chosen="", share=False, member=None,
) -> Response:  # fmt: skip
    a, l_, n = _day(arrives), _day(leaves), _people(people)
    form = {"arrives": arrives or "", "leaves": leaves or "", "people": people or "1"}
    problem = None
    if a is None or l_ is None:
        problem = en.BOOKING_PICK_DAYS
    elif n is None:
        problem = en.BOOKING_PICK_PEOPLE.format(most=MOST_PEOPLE)
    elif l_ <= a:
        problem = as_sentence(en.BOOKING_LEAVE_BEFORE_ARRIVAL)
    elif l_ <= bookings.today(db) or (booking is None and a < bookings.today(db)):
        problem = as_sentence(en.BOOKING_IN_THE_PAST)
    member = member or current.member
    options, nearest, shared = [], None, []
    if problem is None:
        options = finding.options(db, member, a, l_, n, without=booking)
        if not options:
            nearest = finding.nearest(db, member, a, l_, n, without=booking)
        shared = finding.shared(db, member, a, l_)
    return _render(
        request,
        current,
        "booking_choose.html",
        status,
        booking=booking,
        form=form,
        problem=problem,
        error=error,
        options=options,
        nearest=nearest,
        nearest_query=urlencode(
            {"arrives": nearest[0].isoformat(), "leaves": nearest[1].isoformat(), "people": n}
        )
        if nearest
        else "",
        shared=[{"s": s, "chat": members.chat_link(s.member)} for s in shared],
        nights=(l_ - a).days if problem is None else 0,
        arrives_on=a,
        leaves_on=l_,
        people=n,
        camping=bool(places.camping_spaces(db)) and member.id == current.member.id,
        member=member,
        for_other=member.id != current.member.id,
        note=booking.note if note is None and booking is not None else (note or ""),
        chosen=chosen,
        share=share,
        who_confirms=_who_confirms(db, current.member),
        action=f"{HOME}/{booking.id}" if booking else HOME,
    )


@router.get("/new")
def choose_place(
    request: Request, db: DB, current: SignedIn,
    arrives: str | None = None, leaves: str | None = None, people: str | None = None,
    member: str | None = None,
) -> Response:  # fmt: skip
    """The places free on every night for these days and people; with the right to,
    for another member (`member`)."""
    return _choose(
        request, db, current, arrives=arrives, leaves=leaves, people=people,
        member=for_whom(db, current, member),
    )  # fmt: skip


async def _form(request: Request) -> dict[str, str]:
    raw = await request.form()
    return {
        k: (v[:TEXT_MAX] if isinstance(v, str) else "")
        for k in ("arrives", "leaves", "people", "place", "note", "share", "kind", "name",
                  "capacity", "spots_needed", "member")
        for v in [raw.get(k, "")]
    }  # fmt: skip


def _stay(db, member, form, booking=None) -> bookings.Stay:
    a, l_, n = _day(form["arrives"]), _day(form["leaves"]), _people(form["people"])
    if a is None or l_ is None or n is None:
        raise bookings.BookingError(en.BOOKING_PICK_DAYS)
    if not form["place"]:
        raise bookings.BookingError(en.BOOKING_NO_PLACE)
    option = finding.find(db, member, form["place"], a, l_, n, without=booking)
    if option is None:
        raise bookings.Taken(en.BOOKING_NO_LONGER_FREE)
    share = form["share"] == "on"
    return bookings.Stay(
        a,
        l_,
        tuple(
            bookings.Place(
                p.people, bed=p.bed, space=p.space, tent=p.tent, van=p.van, open_to_share=share
            )
            for p in option.places
        ),
        form["note"] or None,
    )


@router.post("")
async def book(request: Request, db: DB, current: CsrfChecked) -> Response:
    """Book the chosen place for the signed-in member, or another one (`member`)."""
    form = await _form(request)
    member = for_whom(db, current, form["member"])
    try:
        bookings.book(db, current.member, _stay(db, member, form), member=member)
    except bookings.NotAllowed as e:
        db.rollback()
        raise HTTPException(status_code=403, detail=as_sentence(str(e))) from None
    except bookings.BookingError as e:
        db.rollback()
        return _choose(
            request, db, current, arrives=form["arrives"], leaves=form["leaves"],
            people=form["people"], error=as_sentence(str(e)), status=409
            if isinstance(e, bookings.Taken) else 400, note=form["note"], chosen=form["place"],
            share=form["share"] == "on", member=member,
        )  # fmt: skip
    db.commit()
    if member.id != current.member.id:
        return RedirectResponse(f"{PLANNING}?done=booked_for", status_code=303)
    done = "booked" if bookings.counts_at_once(db, current.member) else "requested"
    return RedirectResponse(f"{HOME}?done={done}", status_code=303)


@router.post("/own")
async def add_own(request: Request, db: DB, current: CsrfChecked) -> Response:
    """Add the member's own tent or van, then back to choosing a place."""
    form = await _form(request)
    back = urlencode({k: form[k] for k in ("arrives", "leaves", "people")})
    try:
        spec = places.OwnSpec(
            kind=form["kind"],
            name=form["name"],
            capacity=form["capacity"] or "0",
            spots_needed=form["spots_needed"] or "1",
        )
        places.add_own(db, current.member, spec)
    except (ValidationError, places.PlacesError) as e:
        db.rollback()
        message = str(e) if isinstance(e, places.PlacesError) else en.BOOKING_OWN_BAD
        return _choose(
            request, db, current, arrives=form["arrives"], leaves=form["leaves"],
            people=form["people"], error=as_sentence(message), status=400,
        )  # fmt: skip
    db.commit()
    return RedirectResponse(f"{HOME}/new?{back}#places", status_code=303)


# --- one booking -------------------------------------------------------------------


@router.get("/{booking_id}")
def change_page(
    request: Request, db: DB, current: SignedIn, booking_id: int,
    arrives: str | None = None, leaves: str | None = None, people: str | None = None,
) -> Response:  # fmt: skip
    """Change the member's own booking: other days, people or place."""
    booking = _booking(db, booking_id, current.member)
    if not booking.holds_places or booking.leaves_on <= bookings.today(db):
        return RedirectResponse(HOME, status_code=303)
    return _choose(
        request, db, current, booking=booking,
        arrives=arrives or booking.arrives_on.isoformat(),
        leaves=leaves or booking.leaves_on.isoformat(),
        people=people or str(booking.people),
        share=any(p.open_to_share for p in booking.places),
    )  # fmt: skip


@router.post("/{booking_id}")
async def change(request: Request, db: DB, current: CsrfChecked, booking_id: int) -> Response:
    booking = _booking(db, booking_id, current.member)
    form = await _form(request)
    try:
        again = bookings.change(
            db, current.member, booking, _stay(db, current.member, form, booking)
        )
    except bookings.NotAllowed as e:
        db.rollback()
        raise HTTPException(status_code=403, detail=as_sentence(str(e))) from None
    except bookings.BookingError as e:
        db.rollback()
        return _choose(
            request, db, current, booking=_booking(db, booking_id, current.member),
            arrives=form["arrives"], leaves=form["leaves"], people=form["people"],
            error=as_sentence(str(e)), status=409 if isinstance(e, bookings.Taken) else 400,
            note=form["note"], chosen=form["place"], share=form["share"] == "on",
        )  # fmt: skip
    db.commit()
    return RedirectResponse(f"{HOME}?done={'changed_again' if again else 'changed'}", 303)


@router.get("/{booking_id}/cancel")
def cancel_page(request: Request, db: DB, current: SignedIn, booking_id: int) -> Response:
    booking = _booking(db, booking_id, current.member)
    return _render(
        request,
        current,
        "booking_cancel.html",
        b=booking,
        where=where(booking),
        nights=(booking.leaves_on - booking.arrives_on).days,
    )


@router.post("/{booking_id}/arrived")
def arrived(db: DB, current: CsrfChecked, booking_id: int) -> Response:
    return _say(db, current, booking_id, bookings.arrive, "arrived")


@router.post("/{booking_id}/left")
def left(db: DB, current: CsrfChecked, booking_id: int) -> Response:
    return _say(db, current, booking_id, bookings.leave, "left")


def _say(db, current, booking_id: int, say, done: str) -> Response:
    """Today is the day the member arrived or left."""
    booking = _booking(db, booking_id, current.member)
    try:
        say(db, current.member, booking, bookings.today(db))
    except bookings.NotAllowed as e:
        db.rollback()
        raise HTTPException(status_code=403, detail=as_sentence(str(e))) from None
    except bookings.BookingError:
        db.rollback()
        return RedirectResponse(HOME, status_code=303)
    db.commit()
    return RedirectResponse(f"{HOME}?done={done}", status_code=303)


@router.post("/{booking_id}/cancel")
def cancel(request: Request, db: DB, current: CsrfChecked, booking_id: int) -> Response:
    booking = _booking(db, booking_id, current.member)
    try:
        bookings.cancel(db, current.member, booking)
    except bookings.NotAllowed as e:
        db.rollback()
        raise HTTPException(status_code=403, detail=as_sentence(str(e))) from None
    except bookings.BookingError:
        db.rollback()
        return RedirectResponse(HOME, status_code=303)
    db.commit()
    return RedirectResponse(f"{HOME}?done=cancelled", status_code=303)
