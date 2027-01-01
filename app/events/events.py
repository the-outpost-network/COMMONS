"""Events: who may create, change, cancel and answer one, with the same checks for
every page and the chat. Callers commit.

| | Any member | The host | Board and admin |
|---|---|---|---|
| Create an event | yes | | yes |
| Answer yes, maybe or no | if invited | yes | if invited |
| Change or cancel it | no | yes | any |

The rights are the roles' (app/events/permissions.py), never role names. Everyone
signed in sees every event. All members are invited unless the host narrows it to a
role or to some people; the host always is, and so is whoever has answered already.

A member has one current answer, changeable until the event starts. With a yes they
can bring people from outside, as a number. The host starts with a yes. When an event
has a limited number of places, a yes that would go over it is refused. The event's
row is locked while someone answers, so two people can't get the same last place.

An event in one of the community's spaces takes it from its start to its end, or without
an end for some hours (app/events/settings.py). A second event there at the same time is
refused, with who has the space and until when. Moving the event moves this along, and
cancelling it frees the space. The space's row is locked while someone takes it.

An event is cancelled with a reason, never deleted. Changing it keeps the answers; a
new time or place is told to everyone who answered, and a cancelled event to everyone
who said yes or maybe; both also to those who have their invitation and haven't answered.
Everyone invited gets one invitation in their private chat. The host hears of any change
someone else makes, and of anyone who answers no in the last day after a yes or maybe.
Reminders come with time (app/events/reminders.py). Each change
publishes an event on the bus (`event.created`, `event.changed`, `event.cancelled`,
`event.answered`) once it is committed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.base import community, members
from app.base import events as bus
from app.base.models import Role, Space, User, utcnow
from app.base.textfmt import day, when_range
from app.events.models import (
    AGENDA_MAX,
    ANSWERS,
    LINK_MAX,
    MAYBE,
    NO,
    REASON_MAX,
    TITLE_MAX,
    YES,
    Event,
    EventAnswer,
    EventInvite,
)
from app.events.permissions import ANSWER_EVENTS, CREATE_EVENTS, MANAGE_EVENTS
from app.events.settings import settings
from app.i18n import en
from app.notifications import outbox
from app.notifications.models import Notification

# The private messages a change causes; their facts are in app/events/messages.py.
INVITED = "event.invited"
CHANGED = "event.changed"
CANCELLED = "event.cancelled"
DROPPED_OUT = "event.dropped_out"
# Those that come with time (app/events/reminders.py).
ASKED_AGAIN = "event.asked_again"
SOON = "event.soon"

# The host hears of a yes or maybe that turns into a no this long before the start.
LATE = timedelta(days=1)

# More than this is a typing mistake, not a number of guests or places.
PEOPLE_MAX = 1000
TAKEN_SHOWN = 3  # events in the way that are named when a space is taken


class EventError(ValueError):
    """A rule was broken; the message can be shown as it is. `field` names the form
    field it is about."""

    def __init__(self, message: str, field: str | None = None):
        super().__init__(message)
        self.field = field


class NotAllowed(EventError):
    """The person may not do this with this event."""


class SpaceTaken(EventError):
    """Another event is in the space then."""


class Full(EventError):
    """There aren't enough places left."""


@dataclass(frozen=True)
class EventSpec:
    """What a person writes about an event. Without roles and people it is for everyone."""

    title: str
    starts_at: datetime
    ends_at: datetime | None = None
    space_id: int | None = None
    call_link: str | None = None
    agenda: str | None = None
    max_people: int | None = None
    guests_allowed: bool = True
    role_ids: frozenset[int] = frozenset()
    user_ids: frozenset[int] = frozenset()


# --- reading -------------------------------------------------------------------------

_WITH_ALL = (
    selectinload(Event.answers).joinedload(EventAnswer.user),
    selectinload(Event.invites),
    selectinload(Event.host),
    selectinload(Event.space),
)


def get(db: Session, event_id: int) -> Event | None:
    return db.get(Event, event_id)


def over_at(db: Session, event: Event) -> datetime:
    """When it is over: its end, or without one, the end of the day it starts."""
    if event.ends_at is not None:
        return event.ends_at
    tz = community.timezone(db)
    day = event.starts_at.astimezone(tz).date()
    return datetime.combine(day + timedelta(days=1), time(), tz)


def is_over(db: Session, event: Event, now: datetime | None = None) -> bool:
    return over_at(db, event) <= (now or utcnow())


def _day_start(db: Session, now: datetime) -> datetime:
    tz = community.timezone(db)
    return datetime.combine(now.astimezone(tz).date(), time(), tz)


def coming(db: Session, now: datetime | None = None) -> list[Event]:
    """Events that aren't over or cancelled, the next one first."""
    now = now or utcnow()
    found = db.scalars(
        select(Event)
        .options(*_WITH_ALL)
        .where(
            Event.cancelled_at.is_(None),
            func.coalesce(Event.ends_at, Event.starts_at) >= _day_start(db, now),
        )
        .order_by(Event.starts_at, Event.id)
    )
    return [e for e in found if not is_over(db, e, now)]


def past(db: Session, limit: int, now: datetime | None = None) -> list[Event]:
    """The latest events that are over, latest first; cancelled ones are left out."""
    now = now or utcnow()
    found = db.scalars(
        select(Event)
        .options(*_WITH_ALL)
        .where(Event.cancelled_at.is_(None), func.coalesce(Event.ends_at, Event.starts_at) <= now)
        .order_by(Event.starts_at.desc(), Event.id.desc())
        # Some of today's have no end and aren't over yet.
        .limit(limit + 20)
    )
    over = []
    for event in found:
        if is_over(db, event, now):
            over.append(event)
        if len(over) == limit:
            break
    return over


def between(db: Session, start: datetime, end: datetime | None = None) -> list[Event]:
    """Events that touch the time from start up to end, or anything after start; cancelled
    ones are left out."""
    query = (
        select(Event)
        .options(*_WITH_ALL)
        .where(
            Event.cancelled_at.is_(None),
            or_(Event.ends_at > start, and_(Event.ends_at.is_(None), Event.starts_at >= start)),
        )
    )
    if end is not None:
        query = query.where(Event.starts_at < end)
    return list(db.scalars(query.order_by(Event.starts_at, Event.id)))


def called_off(db: Session, now: datetime | None = None) -> list[Event]:
    """Cancelled events whose time has not passed: people may still look for them."""
    now = now or utcnow()
    found = db.scalars(
        select(Event)
        .options(*_WITH_ALL)
        .where(Event.cancelled_at.is_not(None), Event.starts_at >= now)
        .order_by(Event.starts_at, Event.id)
    )
    return list(found)


def answer_of(event: Event, member: User) -> EventAnswer | None:
    return next((a for a in event.answers if a.user_id == member.id), None)


def headcount(event: Event) -> int:
    """How many people come: every yes, and the guests they bring."""
    return sum(1 + a.guests for a in event.answers if a.answer == YES and a.user.is_active)


def coming_text(event: Event) -> str:
    """ "3 people coming", or "3 of 10 places taken"."""
    n = headcount(event)
    if event.max_people is not None:
        return en.EVENTS_COMING_OF.format(n=n, places=event.max_people)
    return en.EVENTS_ONE_COMING if n == 1 else en.EVENTS_N_COMING.format(n=n)


def is_full(event: Event) -> bool:
    return event.max_people is not None and headcount(event) >= event.max_people


def is_invited(event: Event, member: User) -> bool:
    if not member.may(ANSWER_EVENTS):
        return False
    if not event.invites or member.id == event.host_id or answer_of(event, member) is not None:
        return True
    roles = {r.id for r in member.current_roles()}
    return any(i.user_id == member.id or i.role_id in roles for i in event.invites)


def may_answer(event: Event, member: User, now: datetime | None = None) -> bool:
    started = event.starts_at <= (now or utcnow())
    return is_invited(event, member) and not event.is_cancelled and not started


def may_change(actor: User, event: Event) -> bool:
    """The host their own, the board and admins any."""
    if not actor.is_active:
        return False
    return actor.may(MANAGE_EVENTS) or (event.host_id == actor.id and actor.may(CREATE_EVENTS))


def open_spaces(db: Session) -> list[Space]:
    """The community's spaces an event can be in, in the community's order."""
    query = select(Space).where(Space.archived_at.is_(None))
    return list(db.scalars(query.order_by(Space.position, Space.name)))


def when(starts: datetime, ends: datetime | None, tz: ZoneInfo) -> str:
    """The time in local time; without an end, only the start."""
    if ends is not None:
        return when_range(starts, ends, tz)
    local = starts.astimezone(tz)
    return f"{day(local)}, {local:%H:%M}"


def may_be_invited(person: User) -> bool:
    return person.may(ANSWER_EVENTS)


def place(event: Event) -> str:
    """Where it is, in a few words."""
    return event.space.name if event.space is not None else en.EVENT_CALL


def where(space: Space | None, call_link: str | None) -> str:
    """Where it is, with the link to the call."""
    parts = [space.name] if space is not None else []
    if call_link:
        parts.append(en.EVENT_CALL_AT.format(link=call_link))
    return ", ".join(parts)


# --- checks --------------------------------------------------------------------------


def _line(value: str | None, limit: int) -> str | None:
    cleaned = " ".join((value or "").split())
    return cleaned[:limit] or None


def _text(value: str | None, limit: int) -> str | None:
    """Several lines, as they were written."""
    lines = (line.rstrip() for line in (value or "").strip().splitlines())
    return "\n".join(lines)[:limit].strip() or None


def _link(value: str | None) -> str | None:
    link = (value or "").strip()
    if not link:
        return None
    try:
        parts = urlsplit(link)
        fine = parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        fine = False
    if not fine or len(link) > LINK_MAX or any(c.isspace() for c in link):
        raise EventError(en.EVENT_BAD_LINK, "call_link")
    return link


def check_spec(
    db: Session, spec: EventSpec, *, event: Event | None = None, now: datetime
) -> EventSpec:
    """The spec, cleaned; or why it can't be. `event`: the one being changed."""
    title = _line(spec.title, TITLE_MAX)
    if title is None:
        raise EventError(en.EVENT_NEEDS_TITLE, "title")
    moved = event is None or spec.starts_at != event.starts_at
    if moved and spec.starts_at <= now:
        raise EventError(en.EVENT_START_PAST, "start")
    if spec.ends_at is not None and spec.ends_at <= spec.starts_at:
        raise EventError(en.EVENT_END_BEFORE_START, "end")
    link = _link(spec.call_link)
    if spec.space_id is None and link is None:
        raise EventError(en.EVENT_NEEDS_PLACE, "space")
    if spec.space_id is not None:
        space = db.get(Space, spec.space_id)
        kept = event is not None and event.space_id == spec.space_id
        if space is None or (space.archived_at is not None and not kept):
            raise EventError(en.EVENT_BAD_SPACE, "space")
        _check_space_free(db, space, spec, event)
    if spec.max_people is not None and not 0 < spec.max_people <= PEOPLE_MAX:
        raise EventError(en.EVENT_BAD_PLACES.format(most=PEOPLE_MAX), "max_people")
    before = _invited_ids(event) if event is not None else (frozenset(), frozenset())
    for role_id in spec.role_ids - before[0]:
        role = db.get(Role, role_id)
        if role is None or role.archived_at is not None:
            raise EventError(en.EVENT_BAD_INVITE, "invites")
    for user_id in spec.user_ids - before[1]:
        person = members.get(db, user_id)
        if person is None or not may_be_invited(person):
            raise EventError(en.EVENT_BAD_INVITE, "invites")
    return EventSpec(
        title=title,
        starts_at=spec.starts_at,
        ends_at=spec.ends_at,
        space_id=spec.space_id,
        call_link=link,
        agenda=_text(spec.agenda, AGENDA_MAX),
        max_people=spec.max_people,
        guests_allowed=spec.guests_allowed,
        role_ids=spec.role_ids,
        user_ids=spec.user_ids,
    )


# --- the space -----------------------------------------------------------------------


def space_until(db: Session, spec: EventSpec, event: Event | None = None) -> datetime | None:
    """Until when the event takes its space. `event`: the one being changed, which keeps
    what it has unless its time or space changes."""
    if spec.space_id is None:
        return None
    if event is not None and _same_time_and_space(spec, event):
        return event.space_until
    return spec.ends_at or spec.starts_at + timedelta(hours=settings(db).open_event_hours)


def _same_time_and_space(spec: EventSpec, event: Event) -> bool:
    return (spec.space_id, spec.starts_at, spec.ends_at) == (
        event.space_id, event.starts_at, event.ends_at,
    )  # fmt: skip


def _check_space_free(db: Session, space: Space, spec: EventSpec, event: Event | None) -> None:
    if event is not None and _same_time_and_space(spec, event):
        return
    query = (
        select(Event)
        .where(
            Event.space_id == space.id,
            Event.cancelled_at.is_(None),
            Event.starts_at < space_until(db, spec),
            Event.space_until > spec.starts_at,
        )
        .order_by(Event.starts_at)
    )
    if event is not None:
        query = query.where(Event.id != event.id)
    there = list(db.scalars(query))
    if not there:
        return
    tz = community.timezone(db)
    named = [
        en.EVENT_SPACE_TAKEN_BY.format(
            title=e.title,
            host=members.member_name(e.host),
            when=when_range(e.starts_at, e.space_until, tz),
        )
        for e in there[:TAKEN_SHOWN]
    ]
    if len(there) > TAKEN_SHOWN:
        named.append(en.EVENT_SPACE_TAKEN_MORE.format(n=len(there) - TAKEN_SHOWN))
    raise SpaceTaken(
        en.EVENT_SPACE_TAKEN.format(space=space.name, events="; ".join(named)), "space"
    )


def _lock_space(db: Session, space_id: int | None) -> None:
    """Of two people taking one space at the same moment, the second waits for the first
    and then sees their event."""
    if space_id is not None:
        db.execute(select(Space.id).where(Space.id == space_id).with_for_update(key_share=True))


def kept_until(
    space: Space | None,
    starts_at: datetime,
    ends_at: datetime | None,
    until: datetime | None,
    tz: ZoneInfo,
    said: str = en.EVENT_SPACE_UNTIL,
) -> str | None:
    """ "Theatre is reserved until 22:00.", for an event without an end."""
    if space is None or ends_at is not None or until is None:
        return None
    start, local = starts_at.astimezone(tz), until.astimezone(tz)
    at = f"{local:%H:%M}" if local.date() == start.date() else f"{day(local)}, {local:%H:%M}"
    return said.format(space=space.name, until=at)


def reserved(db: Session, event: Event) -> str | None:
    """`kept_until` of an event that is there."""
    tz = community.timezone(db)
    return kept_until(event.space, event.starts_at, event.ends_at, event.space_until, tz)


def _invited_ids(event: Event) -> tuple[frozenset[int], frozenset[int]]:
    roles = frozenset(i.role_id for i in event.invites if i.role_id is not None)
    people = frozenset(i.user_id for i in event.invites if i.user_id is not None)
    return roles, people


def _check_active(actor: User) -> None:
    if not actor.is_active:
        raise NotAllowed(en.EVENT_DEACTIVATED)


def _still_on(db: Session, event: Event, now: datetime) -> None:
    if event.is_cancelled:
        raise EventError(en.EVENT_IS_CANCELLED)
    if is_over(db, event, now):
        raise EventError(en.EVENT_IS_OVER)


def _locked(db: Session, event: Event) -> Event:
    """The event's row, locked until the commit, with its answers as they are now."""
    db.flush()
    return db.scalars(
        select(Event)
        .options(selectinload(Event.answers).joinedload(EventAnswer.user))
        .where(Event.id == event.id)
        .with_for_update(of=Event)
        .execution_options(populate_existing=True)
    ).one()


# --- telling -------------------------------------------------------------------------


def _publish(db: Session, kind: str, event: Event, actor: User, **more) -> None:
    data = {
        "event_id": event.id,
        "title": event.title,
        "by": actor.id,
        "starts_at": event.starts_at.isoformat(),
        **more,
    }
    bus.publish(db, bus.Event(f"event.{kind}", data))


def _tell(
    db: Session, kind: str, event: Event, to: set[int], actor: User, now: datetime, **details
) -> None:
    """Queue a private message for each of `to`, never for the one who acted."""
    for user_id in sorted(to - {actor.id}):
        subject = ("event", event.id)
        outbox.queue(
            db, kind, user=user_id, subject=subject, details={"by": actor.id, **details}, now=now
        )


def _invite(db: Session, event: Event, actor: User, now: datetime) -> None:
    """Queue the invitation of everyone invited who has none yet and hasn't answered."""
    subject = ("event", event.id)
    had = set(
        db.scalars(
            select(Notification.user_id).where(
                Notification.kind == INVITED,
                Notification.subject_kind == subject[0],
                Notification.subject_id == subject[1],
            )
        )
    )
    invited = {
        p.id
        for p in members.list_members(db)
        if is_invited(event, p) and answer_of(event, p) is None
    }
    _tell(db, INVITED, event, invited - had, actor, now)


def _still_asked(db: Session, event: Event) -> set[int]:
    """Who has read their invitation, or could have, and hasn't answered."""
    sent = select(Notification.user_id).where(
        Notification.kind == INVITED,
        Notification.subject_kind == "event",
        Notification.subject_id == event.id,
        Notification.sent_at.is_not(None),
    )
    people = db.scalars(select(User).where(User.id.in_(sent)))
    return {p.id for p in people if is_invited(event, p) and answer_of(event, p) is None}


def when_and_where(event: Event) -> dict:
    """What a message about a change has to compare; readable again from its details."""
    return {
        "starts_at": event.starts_at.isoformat(),
        "ends_at": event.ends_at.isoformat() if event.ends_at else None,
        "space_id": event.space_id,
        "call_link": event.call_link,
    }


# --- creating, changing, cancelling ----------------------------------------------------


def _write(db: Session, event: Event, spec: EventSpec, *, new: bool = False) -> None:
    event.space_until = space_until(db, spec, None if new else event)
    event.title = spec.title
    event.agenda = spec.agenda
    event.starts_at = spec.starts_at
    event.ends_at = spec.ends_at
    event.space_id = spec.space_id
    event.call_link = spec.call_link
    event.max_people = spec.max_people
    event.guests_allowed = spec.guests_allowed
    kept = [i for i in event.invites if i.role_id in spec.role_ids or i.user_id in spec.user_ids]
    roles = {i.role_id for i in kept}
    people = {i.user_id for i in kept}
    event.invites = [
        *kept,
        *(EventInvite(role_id=r) for r in sorted(spec.role_ids - roles)),
        *(EventInvite(user_id=u) for u in sorted(spec.user_ids - people)),
    ]


def create(db: Session, actor: User, spec: EventSpec, *, now: datetime | None = None) -> Event:
    """A new event with the actor as its host, who is counted as coming."""
    now = now or utcnow()
    _check_active(actor)
    if not actor.may(CREATE_EVENTS):
        raise NotAllowed(en.EVENT_NOT_CREATOR)
    _lock_space(db, spec.space_id)
    spec = check_spec(db, spec, now=now)
    event = Event(host_id=actor.id, created_at=now)
    _write(db, event, spec, new=True)
    db.add(event)
    db.flush()
    db.add(EventAnswer(event_id=event.id, user_id=actor.id, answer=YES, guests=0, answered_at=now))
    db.flush()
    db.refresh(event)
    _publish(db, "created", event, actor)
    _invite(db, event, actor, now)
    return event


def _summary(event: Event) -> tuple:
    roles, people = _invited_ids(event)
    return (
        event.title, event.agenda, event.max_people, event.guests_allowed, roles, people,
        *when_and_where(event).values(),
    )  # fmt: skip


def change(
    db: Session, actor: User, event: Event, spec: EventSpec, *, now: datetime | None = None
) -> None:
    """Change an event that isn't over. The answers stay."""
    now = now or utcnow()
    if not may_change(actor, event):
        raise NotAllowed(en.EVENT_NOT_YOURS)
    event = _locked(db, event)
    _still_on(db, event, now)
    _lock_space(db, spec.space_id)
    spec = check_spec(db, spec, event=event, now=now)
    there = headcount(event)
    fewer = spec.max_people is not None and spec.max_people != event.max_people
    if fewer and spec.max_people < there:
        raise EventError(en.EVENT_PLACES_TAKEN.format(n=there), "max_people")
    before, was = _summary(event), when_and_where(event)
    old_title = event.title
    _write(db, event, spec)
    db.flush()
    db.expire(event, ["space"])
    if _summary(event) == before:
        return
    _publish(db, "changed", event, actor)
    told = {event.host_id}
    if when_and_where(event) != was:
        told |= {a.user_id for a in event.answers} | _still_asked(db, event)
    _tell(db, CHANGED, event, told, actor, now, before={"title": old_title, **was})
    _invite(db, event, actor, now)


def cancel(
    db: Session, actor: User, event: Event, reason: str, *, now: datetime | None = None
) -> None:
    """Cancel an event, with the reason its people read. It stays, and so do the answers."""
    now = now or utcnow()
    if not may_change(actor, event):
        raise NotAllowed(en.EVENT_NOT_YOURS)
    event = _locked(db, event)
    _still_on(db, event, now)
    why = _line(reason, REASON_MAX)
    if why is None:
        raise EventError(en.EVENT_NEEDS_REASON, "reason")
    event.cancelled_at = now
    event.cancelled_by = actor.id
    event.cancel_reason = why
    db.flush()
    _publish(db, "cancelled", event, actor)
    told = {a.user_id for a in event.answers if a.answer != NO} | {event.host_id}
    told |= _still_asked(db, event)
    _tell(db, CANCELLED, event, told, actor, now)


# --- answering -------------------------------------------------------------------------


def is_late_no(event: Event, was: str | None, said: str, now: datetime) -> bool:
    """Someone who was coming, or perhaps, isn't any more, shortly before the start."""
    return was in (YES, MAYBE) and said == NO and event.starts_at - now <= LATE


def answer(
    db: Session,
    member: User,
    event: Event,
    said: str,
    guests: int | None = None,
    *,
    now: datetime | None = None,
) -> EventAnswer:
    """The member's own answer, in place of the one before. `guests` None keeps how many
    they bring; only a yes brings any."""
    now = now or utcnow()
    _check_active(member)
    if said not in ANSWERS:
        raise EventError(en.EVENT_BAD_ANSWER, "answer")
    event = _locked(db, event)
    if event.is_cancelled:
        raise EventError(en.EVENT_IS_CANCELLED)
    if event.starts_at <= now:
        raise EventError(en.EVENT_HAS_STARTED)
    if not is_invited(event, member):
        raise NotAllowed(en.EVENT_NOT_INVITED)
    before = answer_of(event, member)
    was = before.answer if before is not None else None
    had = before.guests if before is not None else 0
    guests = had if guests is None else guests
    if said != YES:
        guests = 0
    if not 0 <= guests <= PEOPLE_MAX:
        raise EventError(en.EVENT_BAD_GUESTS, "guests")
    if guests > had and not event.guests_allowed:
        raise EventError(en.EVENT_NO_GUESTS, "guests")
    mine = 1 + had if before is not None and before.answer == YES else 0
    if said == YES and event.max_people is not None and 1 + guests > mine:
        left = event.max_people - (headcount(event) - mine)
        if 1 + guests > left:
            raise Full(_full_text(left), "guests")
    if before is None:
        current = EventAnswer(event_id=event.id, user_id=member.id)
        db.add(current)
    else:
        current = before
    current.answer, current.guests, current.answered_at = said, guests, now
    db.flush()
    db.refresh(event, ["answers"])
    _publish(db, "answered", event, member, answer=said, guests=guests)
    if is_late_no(event, was, said, now):
        _tell(db, DROPPED_OUT, event, {event.host_id}, member, now, was=was, guests=had)
    return current


def _full_text(left: int) -> str:
    if left <= 0:
        return en.EVENT_FULL
    return en.EVENT_ONE_LEFT if left == 1 else en.EVENT_FEW_LEFT.format(n=left)


# --- the member's data -----------------------------------------------------------------


def export(db: Session, member: User) -> dict[str, list[dict]]:
    """The events the member hosts or was invited to by name, and their answers."""
    named = select(EventInvite.event_id).where(EventInvite.user_id == member.id)
    answered = {
        a.event_id: a
        for a in db.scalars(select(EventAnswer).where(EventAnswer.user_id == member.id))
    }
    rows = db.scalars(
        select(Event)
        .where((Event.host_id == member.id) | Event.id.in_(named) | Event.id.in_(answered))
        .order_by(Event.id)
    )

    def one(e: Event) -> dict:
        mine = answered.get(e.id)
        hosted = e.host_id == member.id
        return {
            "id": e.id,
            "title": e.title,
            "starts_at": e.starts_at.isoformat(),
            "ends_at": e.ends_at.isoformat() if e.ends_at else None,
            "place": place(e),
            "hosted_by_me": hosted,
            "agenda": e.agenda if hosted else None,
            "my_answer": mine.answer if mine else None,
            "my_guests": mine.guests if mine else 0,
            "answered_at": mine.answered_at.isoformat() if mine else None,
            "cancelled_at": e.cancelled_at.isoformat() if e.cancelled_at else None,
        }

    return {"events": [one(e) for e in rows]}
