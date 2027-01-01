"""Events on the web: /events*. For every signed-in member.

The list shows what is coming first, then the latest that are over; each line has the
time, the place, the host, how many come and the member's own answer, with Yes, Maybe
and No one tap away. A form creates an event: title, start and place are needed. The
page of one event has the agenda, the number of guests, who answered what, and for
the host, the board and admins, changing and cancelling. Everything goes through
`app.events.events` as the signed-in member. Every POST needs the CSRF token and
redirects afterwards.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from app.base import community, members
from app.base.auth import DB, CsrfChecked, CurrentSession, SignedIn
from app.base.features import PageSection
from app.base.models import User
from app.events import events
from app.events.events import EventError, EventSpec
from app.events.models import ANSWERS, MAYBE, NO, YES, Event, EventAnswer
from app.events.permissions import CREATE_EVENTS
from app.events.settings import settings
from app.i18n import en

router = APIRouter(prefix="/events")
HOME = "/events"
PAST_SHOWN = 20
TEXTS = ("title", "start", "end", "space", "call_link", "agenda", "max_people")
# Where a one-tap answer goes back to.
BACK = {"board": "/#events", "list": HOME}


@dataclass(frozen=True)
class Line:
    """One event as a line of a list."""

    event: Event
    when: str
    place: str
    host: str
    coming: str
    mine: EventAnswer | None
    can_answer: bool


def _line(db: Session, event: Event, member: User) -> Line:
    return Line(
        event=event,
        when=events.when(event.starts_at, event.ends_at, community.timezone(db)),
        place=events.place(event),
        host=members.member_name(event.host),
        coming=events.coming_text(event),
        mine=events.answer_of(event, member),
        can_answer=events.may_answer(event, member),
    )


def _render(request: Request, current: CurrentSession, template: str, status=200, **context):
    return request.app.state.templates.TemplateResponse(
        request, template, {"current": current, "nav": "events", **context}, status_code=status
    )


def _event(db: Session, event_id: int) -> Event:
    event = events.get(db, event_id)
    if event is None:
        raise HTTPException(status_code=404)
    return event


@router.get("")
def event_list(request: Request, db: DB, current: SignedIn) -> Response:
    member = current.member
    ahead = sorted([*events.coming(db), *events.called_off(db)], key=lambda e: (e.starts_at, e.id))
    return _render(
        request,
        current,
        "events.html",
        coming=[_line(db, e, member) for e in ahead],
        past=[_line(db, e, member) for e in events.past(db, PAST_SHOWN)],
        may_create=member.may(CREATE_EVENTS),
    )


# --- the form ----------------------------------------------------------------------------


@dataclass
class Form:
    """What the form holds, as it was typed."""

    texts: dict[str, str]
    guests_allowed: bool = True
    roles: frozenset[str] = frozenset()
    people: frozenset[str] = frozenset()

    def __getattr__(self, name: str) -> str:
        try:
            return self.__dict__["texts"][name]
        except KeyError:
            raise AttributeError(name) from None

    @property
    def uses_more(self) -> bool:
        """Something behind "More" is filled in, so it has to be open."""
        return bool(self.texts["max_people"] or self.roles or self.people) or (
            not self.guests_allowed
        )


async def _read(request: Request) -> Form:
    raw = await request.form()
    return Form(
        texts={k: str(raw.get(k, "")).strip() for k in TEXTS},
        guests_allowed=raw.get("guests_allowed") == "yes",
        roles=frozenset(str(v) for v in raw.getlist("role")),
        people=frozenset(str(v) for v in raw.getlist("person")),
    )


def _local(t: datetime | None, tz: ZoneInfo) -> str:
    """For a datetime-local input."""
    return "" if t is None else t.astimezone(tz).strftime("%Y-%m-%dT%H:%M")


def _form_of(db: Session, event: Event) -> Form:
    tz = community.timezone(db)
    return Form(
        texts={
            "title": event.title,
            "start": _local(event.starts_at, tz),
            "end": _local(event.ends_at, tz),
            "space": str(event.space_id or ""),
            "call_link": event.call_link or "",
            "agenda": event.agenda or "",
            "max_people": str(event.max_people or ""),
        },
        guests_allowed=event.guests_allowed,
        roles=frozenset(str(i.role_id) for i in event.invites if i.role_id is not None),
        people=frozenset(str(i.user_id) for i in event.invites if i.user_id is not None),
    )


def _time(raw: str, tz: ZoneInfo) -> datetime | None:
    if not raw:
        return None
    local = datetime.fromisoformat(raw)
    if local.tzinfo is not None:
        raise ValueError(raw)
    return local.replace(tzinfo=tz)


def _whole(raw: str) -> int | None:
    """A whole number as typed; None when empty."""
    if not raw:
        return None
    if not (raw.isascii() and raw.isdigit() and len(raw) <= 9):
        raise ValueError(raw)
    return int(raw)


def _ids(raw: frozenset[str]) -> frozenset[int]:
    return frozenset(i for i in (_whole(r) for r in raw) if i is not None)


def _spec(db: Session, form: Form, event: Event | None) -> tuple[EventSpec | None, dict]:
    tz = community.timezone(db)
    errors: dict[str, str] = {}
    read: dict[str, Any] = {}
    for name, parse, raw, message in (
        ("start", lambda r: _time(r, tz), form.start, en.EVENT_BAD_TIME),
        ("end", lambda r: _time(r, tz), form.end, en.EVENT_BAD_TIME),
        ("space", _whole, form.space, en.EVENT_BAD_SPACE),
        (
            "max_people",
            _whole,
            form.max_people,
            en.EVENT_BAD_PLACES.format(most=events.PEOPLE_MAX),
        ),
        ("role_ids", _ids, form.roles, en.EVENT_BAD_INVITE),
        ("user_ids", _ids, form.people, en.EVENT_BAD_INVITE),
    ):
        try:
            read[name] = parse(raw)
        except (ValueError, OverflowError):
            errors["invites" if name in ("role_ids", "user_ids") else name] = message
    if not form.title:
        errors["title"] = en.EVENT_NEEDS_TITLE
    if "start" in read and read["start"] is None:
        errors["start"] = en.EVENT_NEEDS_START
    if not form.space and not form.call_link:
        errors["space"] = en.EVENT_NEEDS_PLACE
    if errors:
        return None, errors
    # The form has minutes: an untouched time stays exactly what it was.
    if event is not None:
        for name, was in (("start", event.starts_at), ("end", event.ends_at)):
            if was is not None and _local(read[name], tz) == _local(was, tz):
                read[name] = was
    spec = EventSpec(
        title=form.title,
        starts_at=read["start"],
        ends_at=read["end"],
        space_id=read["space"],
        call_link=form.call_link or None,
        agenda=form.agenda or None,
        max_people=read["max_people"],
        guests_allowed=form.guests_allowed,
        role_ids=read["role_ids"],
        user_ids=read["user_ids"],
    )
    return spec, {}


def _end_hint(db: Session) -> str:
    hours = settings(db).open_event_hours
    return en.EVENT_FIELD_END_HINT.format(
        time=en.EVENT_ONE_HOUR if hours == 1 else en.EVENT_N_HOURS.format(n=hours)
    )


def _form_context(db: Session, form: Form, errors: dict, event: Event | None = None) -> dict:
    roles, people = members.roles(db), members.list_members(db)
    theirs = {r.id for p in people if events.may_be_invited(p) for r in p.current_roles()}
    spaces = events.open_spaces(db)
    if event is not None and event.space is not None and event.space not in spaces:
        spaces.append(event.space)
    return {
        "form": form,
        "errors": errors,
        "spaces": spaces,
        "end_hint": _end_hint(db),
        # Only whom it makes sense to invite: people who may answer, and their roles.
        "roles": [r for r in roles if r.id in theirs or str(r.id) in form.roles],
        "people": [p for p in people if events.may_be_invited(p) or str(p.id) in form.people],
        "who": members.member_name,
    }


@router.get("/new")
def new_form(request: Request, db: DB, current: SignedIn) -> Response:
    form = Form(texts=dict.fromkeys(TEXTS, ""))
    return _render(request, current, "event_form.html", **_form_context(db, form, {}))


@router.post("")
async def create(request: Request, db: DB, current: CsrfChecked) -> Response:
    form = await _read(request)
    spec, errors = _spec(db, form, None)
    if spec is not None:
        try:
            event = events.create(db, current.member, spec)
        except events.NotAllowed as e:
            db.rollback()
            raise HTTPException(status_code=403, detail=str(e)) from e
        except EventError as e:
            db.rollback()
            errors = {e.field or "title": str(e)}
        else:
            db.commit()
            return RedirectResponse(f"{HOME}/{event.id}", status_code=303)
    context = _form_context(db, form, errors)
    return _render(request, current, "event_form.html", 400, **context)


# --- one event -----------------------------------------------------------------------------


def _answered(event: Event) -> list[tuple[str, list[str]]]:
    """Who said what: a heading and the names, for each answer someone gave."""
    out = []
    for said, heading in ((YES, en.EVENT_SAID_YES), (MAYBE, en.EVENT_SAID_MAYBE),
                          (NO, en.EVENT_SAID_NO)):  # fmt: skip
        names = [
            members.member_name(a.user) + (en.EVENT_PLUS.format(n=a.guests) if a.guests else "")
            for a in event.answers
            if a.answer == said and a.user.is_active
        ]
        if names:
            out.append((heading, names))
    return out


def _invited(event: Event) -> str:
    names = [i.role.name for i in event.invites if i.role is not None]
    names += [members.member_name(i.user) for i in event.invites if i.user is not None]
    return en.EVENT_INVITED.format(who=", ".join(names)) if names else en.EVENT_INVITED_ALL


def _one(
    request, db, current, event: Event, *, form=None, errors=None, problem=None, status=200
) -> Response:
    member = current.member
    over = events.is_over(db, event)
    may_change = events.may_change(member, event) and not event.is_cancelled and not over
    return _render(
        request,
        current,
        "event.html",
        status,
        line=_line(db, event, member),
        answered=_answered(event),
        invited=_invited(event),
        over=over,
        reserved=None if over or event.is_cancelled else events.reserved(db, event),
        not_invited=not events.is_invited(event, member),
        may_change=may_change,
        cancelled_by=members.member_name(db.get(User, event.cancelled_by))
        if event.is_cancelled
        else None,
        problem=problem,
        changing=form is not None,
        **_form_context(db, form or _form_of(db, event), errors or {}, event),
    )


@router.get("/{event_id}")
def one_event(request: Request, db: DB, current: SignedIn, event_id: int) -> Response:
    return _one(request, db, current, _event(db, event_id))


@router.post("/{event_id}")
async def change(request: Request, db: DB, current: CsrfChecked, event_id: int) -> Response:
    event = _event(db, event_id)
    if not events.may_change(current.member, event):
        raise HTTPException(status_code=403, detail=en.EVENT_NOT_YOURS)
    form = await _read(request)
    spec, errors = _spec(db, form, event)
    if spec is None:
        return _one(request, db, current, event, form=form, errors=errors, status=400)
    try:
        events.change(db, current.member, event, spec)
    except EventError as e:
        db.rollback()
        found = _event(db, event_id)
        if e.field is None:
            return _one(request, db, current, found, problem=str(e), status=409)
        errors = {e.field: str(e)}
        return _one(request, db, current, found, form=form, errors=errors, status=400)
    db.commit()
    return RedirectResponse(f"{HOME}/{event_id}", status_code=303)


@router.post("/{event_id}/cancel")
async def cancel(request: Request, db: DB, current: CsrfChecked, event_id: int) -> Response:
    event = _event(db, event_id)
    reason = str((await request.form()).get("reason", ""))
    try:
        events.cancel(db, current.member, event, reason)
    except events.NotAllowed as e:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(e)) from e
    except EventError as e:
        db.rollback()
        return _one(request, db, current, _event(db, event_id), problem=str(e), status=409)
    db.commit()
    return RedirectResponse(f"{HOME}/{event_id}", status_code=303)


@router.post("/{event_id}/answer")
async def answer(request: Request, db: DB, current: CsrfChecked, event_id: int) -> Response:
    """Yes, maybe or no, from any list or the event's page. Without a number of guests
    the member keeps the one they gave before."""
    event = _event(db, event_id)
    raw = await request.form()
    back = BACK.get(str(raw.get("back", "")), f"{HOME}/{event_id}")
    said = str(raw.get("answer", ""))
    try:
        try:
            guests = _whole(str(raw.get("guests", "")).strip()) if said in ANSWERS else None
        except ValueError:
            raise EventError(en.EVENT_BAD_GUESTS) from None
        # On the event's page an emptied field means nobody comes along.
        if guests is None and "guests" in raw:
            guests = 0
        events.answer(db, current.member, event, said, guests)
    except events.NotAllowed as e:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(e)) from e
    except EventError as e:
        db.rollback()
        return _one(request, db, current, _event(db, event_id), problem=str(e), status=409)
    db.commit()
    return RedirectResponse(back, status_code=303)


# --- the board -----------------------------------------------------------------------------


def board_section(db: Session, member: User) -> PageSection:
    """The next event, with the member's answer to it."""
    ahead = events.coming(db)
    return PageSection(
        "board_events.html",
        {"next": _line(db, ahead[0], member) if ahead else None, "more": max(len(ahead) - 1, 0)},
    )
