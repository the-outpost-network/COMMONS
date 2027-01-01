"""Events in the chat: "film night on Friday at 8 in the theatre", "count me in", "yes,
with two friends", "who is coming on Friday?".

With a message that names an event, or a space with events coming up, the model sees
them, who comes and what the member answered. Tools list what is coming, take the
member's answer, and create an event. Each acts as the member through
`app.events.events`, the same functions and rights checks as the web. Everyone invited is
told of a new event at once, so creating one is two steps (app/base/drafts.py):
`create_event` writes down what COMMONS understood and says it, and `confirm_event`
creates it, but only from a later message, once the member has seen it. If the space is
taken then, nothing is written down and the member hears who has it and until when. An
answer is the member's own and can be changed, so it is taken at once.

Everyone sees every event and who comes, so all of this works in a room others read too.
Changing and cancelling an event are on the web.
"""

from __future__ import annotations

import re
from datetime import datetime

from langchain_core.tools import BaseTool
from sqlalchemy.orm import Session

from app.base import community, drafts, members
from app.base.assistant_tools import tool
from app.base.chat_parts import ChatPart, Turn
from app.base.days import check_as_said, read_time
from app.base.models import Role, Space, User
from app.events import events
from app.events.events import EventError, EventSpec
from app.events.models import ANSWERS, MAYBE, NO, YES, Event, EventAnswer
from app.events.permissions import ANSWER_EVENTS, CREATE_EVENTS
from app.i18n import en

DRAFT = "event"
SHOWN = 8  # events the model sees at once; the prompt has to stay short
PAST = 5  # events that are over which look_up still knows
_NUMBER = re.compile(r"#(\d+)\b.*|(\d+)")


# --- an event in words -----------------------------------------------------------------


def describe(db: Session, event: Event) -> str:
    """Its number, title, time and place."""
    return en.EVENT_CHAT_LINE.format(
        id=event.id,
        title=event.title,
        when=events.when(event.starts_at, event.ends_at, community.timezone(db)),
        where=events.where(event.space, event.call_link),
    )


def with_guests(answer: EventAnswer) -> str:
    """ ", with 2 guests", or nothing."""
    if not answer.guests:
        return ""
    if answer.guests == 1:
        return en.EVENT_CHAT_ONE_GUEST
    return en.EVENT_CHAT_GUESTS.format(n=answer.guests)


def _who(event: Event, said: str) -> str:
    there = [a for a in event.answers if a.answer == said and a.user.is_active]
    return "; ".join(members.member_name(a.user) + with_guests(a) for a in there)


def _mine(event: Event, member: User) -> str:
    mine = events.answer_of(event, member)
    if mine is not None:
        return en.EVENT_CHAT_THEIR_ANSWER.format(
            answer=en.EVENT_ANSWERS[mine.answer], guests=with_guests(mine)
        )
    if events.is_invited(event, member):
        return en.EVENT_CHAT_NOT_ANSWERED
    return en.EVENT_CHAT_NOT_INVITED


def about(
    db: Session, event: Event, member: User | None, now: datetime, *, agenda: bool = True
) -> str:
    """An event, who runs it, who comes, and what the member answered."""
    said = [describe(db, event) + "."]
    if event.is_cancelled:
        by = members.member_name(members.get(db, event.cancelled_by))
        said.append(en.EVENT_CANCELLED_BY.format(who=by, reason=event.cancel_reason) + ".")
        return " ".join(said)
    if events.is_over(db, event, now):
        said.append(en.EVENT_IS_OVER)
    elif until := events.reserved(db, event):
        said.append(until)
    said.append(en.EVENTS_HOST.format(who=members.member_name(event.host)) + ".")
    said.append(
        en.EVENT_CHAT_COMING.format(
            n=events.headcount(event), who=_who(event, YES) or en.EVENT_CHAT_NOBODY_YET
        )
    )
    for answer in (MAYBE, NO):
        if who := _who(event, answer):
            said.append(en.EVENT_CHAT_SAID[answer].format(who=who))
    if event.max_people is not None:
        said.append(en.EVENT_CHAT_PLACES.format(n=event.max_people))
    if agenda and event.agenda:
        said.append(en.EVENT_CHAT_AGENDA.format(text=event.agenda))
    if member is not None:
        said.append(_mine(event, member))
    return " ".join(said)


def listing(db: Session, member: User | None, now: datetime) -> str:
    ahead = events.coming(db, now)
    if not ahead:
        return en.EVENTS_AHEAD_NONE
    lines = [about(db, e, member, now, agenda=False) for e in ahead[:SHOWN]]
    if len(ahead) > SHOWN:
        lines.append(en.EVENT_CHAT_AND_MORE.format(n=len(ahead) - SHOWN))
    return "\n".join(lines)


# --- which event is meant ----------------------------------------------------------------


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", text.casefold()) if len(w) > 3}


def _says(words: str, name: str) -> bool:
    """The name as it is, as words of its own."""
    found = re.search(rf"(?<!\w){re.escape(name.casefold())}(?!\w)", words.casefold())
    return found is not None


def _names(words: str, event: Event) -> bool:
    return bool(_words(words) & _words(event.title)) or _says(words, event.title)


def _is_in(words: str, event: Event) -> bool:
    return event.space is not None and _says(words, event.space.name)


def named(db: Session, words: str, member: User | None, now: datetime) -> list[str]:
    """The events whose title the words name: coming, cancelled, or over lately. Also
    those coming up in a space the words name."""
    ahead = events.coming(db, now)
    known = [*ahead, *events.called_off(db, now), *events.past(db, PAST, now)]
    found = [e for e in known if _names(words, e)]
    found += [e for e in ahead if e not in found and _is_in(words, e)]
    return [about(db, e, member, now) for e in found][:SHOWN]


def pick(db: Session, candidates: list[Event], words: str) -> Event | str:
    """The event the member means, or what to say instead: none fits, or which one?"""
    words = words.strip()
    if number := _NUMBER.fullmatch(words):
        wanted = int(number.group(1) or number.group(2))
        found = [e for e in candidates if e.id == wanted]
    else:
        found = [e for e in candidates if e.title.casefold() == words.casefold()]
        if not found:
            said = _words(words)
            scored = [(len(said & _words(e.title)), e) for e in candidates]
            best = max((n for n, _ in scored), default=0)
            found = [e for n, e in scored if best and n == best]
    if len(found) == 1:
        return found[0]
    if not candidates:
        return en.EVENT_CHAT_NONE_TO_PICK
    listed = "; ".join(describe(db, e) for e in (found or candidates)[:SHOWN])
    said = en.EVENT_CHAT_WHICH if found else en.EVENT_CHAT_NO_SUCH
    return said.format(events=listed)


# --- answering -------------------------------------------------------------------------


def give_answer(
    db: Session, member: User, event: Event, said: str, guests: int | None, now: datetime
) -> str:
    """Take the member's answer; what the model reads."""
    before = events.answer_of(event, member)
    was = before.answer if before is not None else None
    try:
        given = events.answer(db, member, event, said, guests, now=now)
    except EventError as e:
        db.rollback()
        return en.EVENT_CHAT_REFUSED.format(reason=e)
    db.commit()
    told = events.is_late_no(event, was, said, now) and event.host_id != member.id
    text = en.EVENT_CHAT_ANSWERED + (en.EVENT_CHAT_HOST_TOLD if told else en.EVENT_CHAT_HOST_SEES)
    return text.format(
        event=describe(db, event),
        answer=en.EVENT_ANSWERS[given.answer],
        guests=with_guests(given),
        n=events.headcount(event),
        host=members.member_name(event.host),
    )


# --- creating --------------------------------------------------------------------------


def _roles(db: Session) -> list[Role]:
    """The roles an event can be for: those of people who may answer."""
    theirs = {
        r.id for p in members.list_members(db) if events.may_be_invited(p)
        for r in p.current_roles()
    }  # fmt: skip
    return [r for r in members.roles(db) if r.id in theirs]


def _invited(db: Session, only_for: str) -> tuple[frozenset[int], frozenset[int]] | str:
    """The roles and people named, or what to say instead."""
    roles, people = set(), set()
    known = {n.casefold(): r.id for r in _roles(db) for n in (r.name, r.slug)}
    for words in (w.strip() for w in only_for.split(",")):
        if not words:
            continue
        role = known.get(words.casefold().removeprefix("the "))
        if role is not None:
            roles.add(role)
            continue
        found = members.named(db, words)
        if not found:
            return en.EVENT_CHAT_NOBODY.format(name=words)
        if len(found) > 1:
            names = ", ".join(members.member_name(m) for m in found)
            return en.EVENT_CHAT_WHICH_PERSON.format(names=names)
        people.add(found[0].id)
    return frozenset(roles), frozenset(people)


def _kept(spec: EventSpec) -> dict:
    """An event as a draft keeps it."""
    return {
        "title": spec.title,
        "starts_at": spec.starts_at.isoformat(),
        "ends_at": spec.ends_at.isoformat() if spec.ends_at else None,
        "space_id": spec.space_id,
        "call_link": spec.call_link,
        "agenda": spec.agenda,
        "max_people": spec.max_people,
        "role_ids": sorted(spec.role_ids),
        "user_ids": sorted(spec.user_ids),
    }


def _spec(details: dict) -> EventSpec:
    ends_at = details["ends_at"]
    return EventSpec(
        **{
            **details,
            "starts_at": datetime.fromisoformat(details["starts_at"]),
            "ends_at": datetime.fromisoformat(ends_at) if ends_at else None,
            "role_ids": frozenset(details["role_ids"]),
            "user_ids": frozenset(details["user_ids"]),
        }
    )


def describe_draft(db: Session, spec: EventSpec) -> str:
    space = db.get(Space, spec.space_id) if spec.space_id else None
    tz = community.timezone(db)
    text = en.EVENT_CHAT_DRAFT_LINE.format(
        title=spec.title,
        when=events.when(spec.starts_at, spec.ends_at, tz),
        where=events.where(space, spec.call_link),
    )
    until = events.space_until(db, spec)
    said = en.EVENT_CHAT_NO_END
    if reserved := events.kept_until(space, spec.starts_at, spec.ends_at, until, tz, said):
        text += ". " + reserved
    who = [db.get(Role, r).name for r in sorted(spec.role_ids)]
    who += [members.member_name(members.get(db, u)) for u in sorted(spec.user_ids)]
    text += ". " + (en.EVENT_INVITED.format(who=", ".join(who)) if who else en.EVENT_INVITED_ALL)
    if spec.max_people is not None:
        text += ". " + en.EVENT_CHAT_PLACES.format(n=spec.max_people).rstrip(".")
    if spec.agenda:
        text += ". " + en.EVENT_CHAT_AGENDA.format(text=spec.agenda)
    return text


def draft(db: Session, turn: Turn, *, spec: EventSpec) -> str:
    """Write the event down as the member's draft, and say what it is."""
    try:
        spec = events.check_spec(db, spec, now=turn.now)
    except EventError as e:
        return en.EVENT_CHAT_REFUSED.format(reason=e)
    details, what = _kept(spec), describe_draft(db, spec)
    waiting = drafts.waiting(db, turn.member, DRAFT, turn.now)
    if waiting is not None and waiting.details == details:
        return en.EVENT_CHAT_ALREADY_WAITING.format(what=what)
    drafts.save(db, turn.member, DRAFT, details, turn.now)
    db.commit()
    return en.EVENT_CHAT_DRAFT.format(what=what)


def confirm(db: Session, turn: Turn) -> str:
    """Create the event the member agreed to: the draft from an earlier message."""
    waiting = drafts.waiting(db, turn.member, DRAFT, turn.now)
    if waiting is None:
        return en.EVENT_CHAT_NO_DRAFT
    if not drafts.from_earlier_message(waiting, turn.now):
        return en.EVENT_CHAT_NOT_SEEN
    spec = _spec(waiting.details)
    if drafts.may_mean_something_else(db, turn, waiting, spec.title):
        db.commit()
        return en.EVENT_CHAT_MEANT.format(what=describe_draft(db, spec))
    drafts.used(db, waiting)
    db.commit()
    try:
        event = events.create(db, turn.member, spec, now=turn.now)
    except EventError as e:
        db.rollback()
        return en.EVENT_CHAT_REFUSED.format(reason=e)
    db.commit()
    return en.EVENT_CHAT_CREATED.format(event=describe(db, event))


# --- the tools -------------------------------------------------------------------------


class EventsChat(ChatPart):
    position = 45

    def sees(self, db: Session, turn: Turn, message: str) -> list[str]:
        """The events the message names, by title or space, or the message it answers."""
        return named(db, message, turn.member, turn.now)

    def look_up(self, db: Session, turn: Turn, words: str) -> list[str]:
        return named(db, words, turn.member, turn.now)

    def tools(self, db: Session, turn: Turn) -> list[BaseTool]:
        member, now = turn.member, turn.now
        if member is None:
            return []
        tz = community.timezone(db)
        spaces = {s.name: s.id for s in events.open_spaces(db)}

        def coming_events() -> str:
            """The community's events coming up: what, when, where, who comes, and what \
the member answered."""
            return listing(db, member, now)

        def answer_event(event: str, answer: str, guests: int | None = None) -> str:
            """Say whether the member comes to an event, or change what they said. At once.

            Args:
                event: The event's number (#12) or its title.
                answer: Whether they come.
                guests: How many people from outside they bring along, if they said.
            """
            ahead = [e for e in events.coming(db, now) if e.starts_at > now]
            found = pick(db, ahead, event)
            if isinstance(found, str):
                return found
            return give_answer(db, member, found, answer, guests, now)

        def create_event(
            title: str,
            day: str,
            time: str = "",
            end: str = "",
            space: str = "",
            call_link: str = "",
            agenda: str = "",
            max_people: int = 0,
            only_for: str = "",
        ) -> str:
            """Write down a new event, a meeting or a gathering the member hosts; \
confirm_event creates it once the member says yes.

            Args:
                title: What it is, in a few words.
                day: The day it starts, in the member's own words, e.g. "friday", "tomorrow", \
"monday next week". Only if they gave a date: YYYY-MM-DD.
                time: The time it starts, as HH:MM. Empty if the member gave no time.
                end: The time it ends, as HH:MM, or the day and the time if it is another \
day. Empty if the member didn't say.
                space: Which of the community's spaces it is in, if one.
                call_link: The link to a call, if the member gave one.
                agenda: What happens there, in the member's words, if they said more.
                max_people: How many can come at most, if the member said. 0 for any number.
                only_for: Who is invited, if not everyone: names of members or roles, \
separated by commas.
            """
            if not time.strip():
                return en.EVENT_CHAT_NEEDS_TIME
            try:
                check_as_said(day, turn.said)
                starts_at = read_time(f"{day} {time}", tz, now)
                ends_at = read_time(end, tz, now, after=starts_at) if end.strip() else None
            except ValueError as e:
                return str(e)
            invited = _invited(db, only_for)
            if isinstance(invited, str):
                return invited
            spec = EventSpec(
                title=title,
                starts_at=starts_at,
                ends_at=ends_at,
                space_id=spaces.get(space),
                call_link=call_link or None,
                agenda=agenda or None,
                max_people=max_people or None,
                role_ids=invited[0],
                user_ids=invited[1],
            )
            return draft(db, turn, spec=spec)

        def confirm_event() -> str:
            """Create the event the member was shown and said yes to. Everyone invited is \
told at once."""
            return confirm(db, turn)

        found = [tool(coming_events)]
        if member.may(ANSWER_EVENTS):
            found.append(tool(answer_event, choices={"answer": ANSWERS}))
        if member.may(CREATE_EVENTS):
            found.append(tool(create_event, choices={"space": ("", *spaces)}))
            found.append(tool(confirm_event))
        return found


CHAT = EventsChat()
