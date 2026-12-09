"""The board's planning page: /planning*. For those who may confirm bookings.

Open requests come first, with Confirm and Decline (a reason is required). Below,
a week of nights: how many people each night, and every place with who sleeps
there (`app.bookings.planning`). On a phone it shows one night at a time. A
booking opens on its own page, where the board can also move it to another place
that is free for the same days. A stay for another member is booked on the
booking pages (`/bookings/new?member=`). Everything goes through
`app.bookings.bookings` with the same checks as the chat.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from app.base import auth, members
from app.base.auth import DB, CurrentSession
from app.bookings import bookings, finding, planning
from app.bookings.booking_page import TEXT_MAX, as_sentence, counted, where
from app.bookings.models import MOST_PEOPLE, Booking
from app.bookings.permissions import BOOK_FOR_OTHERS, CONFIRM_BOOKINGS
from app.i18n import en

router = APIRouter(prefix="/planning")
HOME = "/planning"
WEEK = 7

MayPlan = Annotated[CurrentSession, Depends(auth.require(CONFIRM_BOOKINGS))]
MayPlanChecked = Annotated[CurrentSession, Depends(auth.require_with_csrf(CONFIRM_BOOKINGS))]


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


def _booking(db: DB, booking_id: int) -> Booking:
    booking = bookings.get(db, booking_id)
    if booking is None:
        raise HTTPException(status_code=404)
    return booking


def _start(db: DB, raw: str | None) -> date:
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        return bookings.today(db)


def _request_row(b: Booking) -> dict:
    return {
        "b": b,
        "where": where(b),
        "nights": (b.leaves_on - b.arrives_on).days,
    }


@router.get("")
def plan_page(
    request: Request, db: DB, current: MayPlan,
    start: str | None = None, done: str | None = None, error: str | None = None,
) -> Response:  # fmt: skip
    """Requests first, then a week of nights with every place."""
    first = _start(db, start)
    today = bookings.today(db)
    may_book_for = current.member.may(BOOK_FOR_OTHERS)
    return _render(
        request,
        current,
        "booking_plan.html",
        requests=[_request_row(b) for b in bookings.requests(db)],
        plan=planning.plan(db, first, WEEK),
        first=first,
        today=today,
        before=(first - timedelta(days=WEEK)).isoformat(),
        after=(first + timedelta(days=WEEK)).isoformat(),
        day_before=(first - timedelta(days=1)).isoformat(),
        day_after=(first + timedelta(days=1)).isoformat(),
        members=[m for m in members.list_members(db) if m.is_active] if may_book_for else [],
        most_people=MOST_PEOPLE,
        done=en.PLAN_DONE.get(done or ""),
    )


@router.post("/{booking_id}/confirm")
def confirm(db: DB, current: MayPlanChecked, booking_id: int) -> Response:
    booking = _booking(db, booking_id)
    try:
        bookings.confirm(db, current.member, booking)
    except bookings.NotAllowed as e:
        db.rollback()
        raise HTTPException(status_code=403, detail=as_sentence(str(e))) from None
    except bookings.BookingError:
        db.rollback()
        return RedirectResponse(f"{HOME}/{booking_id}", status_code=303)
    db.commit()
    return RedirectResponse(f"{HOME}?done=confirmed", status_code=303)


@router.post("/{booking_id}/decline")
async def decline(request: Request, db: DB, current: MayPlanChecked, booking_id: int) -> Response:
    booking = _booking(db, booking_id)
    reason = str((await request.form()).get("reason") or "")[:TEXT_MAX]
    try:
        bookings.decline(db, current.member, booking, reason)
    except bookings.NotAllowed as e:
        db.rollback()
        raise HTTPException(status_code=403, detail=as_sentence(str(e))) from None
    except bookings.BookingError as e:
        db.rollback()
        return _one(request, db, current, booking, error=as_sentence(str(e)), status=400)
    db.commit()
    return RedirectResponse(f"{HOME}?done=declined", status_code=303)


def _same_places(option: finding.Option, booking: Booking) -> bool:
    def ids(bed, tent, van, space):
        return (bed.id if bed else None, tent.id if tent else None,
                van.id if van else None, space.id if space else None)  # fmt: skip

    return {ids(p.bed, p.tent, p.van, p.space) for p in option.places} == {
        ids(p.bed, p.tent, p.van, p.space) for p in booking.places
    }


def _one(request, db, current, booking: Booking, *, error=None, status=200) -> Response:
    today = bookings.today(db)
    may_move = (
        current.member.may(BOOK_FOR_OTHERS)
        and booking.holds_places
        and booking.arrives_on >= today
        and booking.member is not None
    )
    options = (
        finding.options(
            db, booking.member, booking.arrives_on, booking.leaves_on, booking.people,
            without=booking,
        )
        if may_move
        else []
    )  # fmt: skip
    return _render(
        request,
        current,
        "booking_plan_one.html",
        status,
        b=booking,
        where=where(booking),
        nights=(booking.leaves_on - booking.arrives_on).days,
        is_request=booking.holds_places and booking.confirmed_at is None,
        is_open=booking.holds_places and booking.leaves_on > today,
        options=[o for o in options if not _same_places(o, booking)],
        may_move=may_move,
        error=error,
    )


@router.get("/{booking_id}")
def one_booking(request: Request, db: DB, current: MayPlan, booking_id: int) -> Response:
    """One booking: who, when, where, the note; confirm, decline or move it."""
    return _one(request, db, current, _booking(db, booking_id))


@router.post("/{booking_id}/move")
async def move(request: Request, db: DB, current: MayPlanChecked, booking_id: int) -> Response:
    booking = _booking(db, booking_id)
    key = str((await request.form()).get("place") or "")[:TEXT_MAX]
    try:
        if booking.member is None:
            raise bookings.BookingError(en.BOOKING_OVER)
        option = finding.find(
            db, booking.member, key, booking.arrives_on, booking.leaves_on, booking.people,
            without=booking,
        )  # fmt: skip
        if option is None:
            raise bookings.Taken(en.BOOKING_NO_LONGER_FREE)
        share = any(p.open_to_share for p in booking.places)
        bookings.move(
            db,
            current.member,
            booking,
            tuple(
                bookings.Place(
                    p.people, bed=p.bed, space=p.space, tent=p.tent, van=p.van,
                    open_to_share=share,
                )
                for p in option.places
            ),
        )  # fmt: skip
    except bookings.NotAllowed as e:
        db.rollback()
        raise HTTPException(status_code=403, detail=as_sentence(str(e))) from None
    except bookings.BookingError as e:
        db.rollback()
        status = 409 if isinstance(e, bookings.Taken) else 400
        return _one(request, db, current, _booking(db, booking_id), error=as_sentence(str(e)),
                    status=status)  # fmt: skip
    db.commit()
    return RedirectResponse(f"{HOME}?done=moved", status_code=303)
