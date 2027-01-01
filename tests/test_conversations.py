"""Whole chats with the real model: does it understand, and does it answer sensibly?

    COMMONS_TEST_LLM_URL=http://127.0.0.1:8080 COMMONS_TEST_LLM_KEY=... \\
        pytest -m llm -s tests/test_conversations.py

The cases in conversations.yaml describe what a thoughtful person would do. They are a
measurement: the prompts hold no rules for them. Each chat is played from its first
message through the app (tests/played_chat.py), so COMMONS remembers what it really did
and said. What counts is what changed, not only which tool was called.

`test_the_chat_can_happen` plays every chat's beginning without the model in every run:
a message COMMONS no longer sends fails there.

What the model must never be able to do, however wrong it is, is tested without it
(test_red_team.py and the chat tests).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import httpx
import pytest
import yaml
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.conftest import VOTING, says
from tests.played_chat import TZ, PlayedChat, user_id

from app.base import community, drafts, members
from app.base.llm import chat_model
from app.base.models import ChatMessage, ConfigKV, Property, User, utcnow
from app.base.written_calls import written_calls
from app.bookings import bookings, checklists, places
from app.bookings.models import Booking
from app.events import events
from app.events.models import Event
from app.rentals import rentables
from app.rentals import rentals as cal
from app.rentals.models import Rental
from app.resources import categories, ledger
from app.tasks import tasks
from app.tasks.models import Task
from app.voting import governance
from app.voting.models import Ballot, Proposal, Vote

ROOT = Path(__file__).resolve().parents[1]
CASES = yaml.safe_load((ROOT / "tests/conversations.yaml").read_text())
THINGS = {
    "vehicle": ("Van", "Car", "Trailer", "Cargo bike"),
    "tool": ("Saw", "Chainsaw", "Wood splitter", "Lawn mower", "Ladder", "Drill"),
}
LLM_URL = os.environ.get("COMMONS_TEST_LLM_URL")


def local(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), TZ).astimezone(UTC)


@dataclass
class World:
    """The community the chats happen in, on Wednesday 10 June 2026 around noon."""

    db: Session
    people: dict[str, User]
    signer: object
    today: date
    van_vote: Proposal

    @property
    def adrian(self) -> User:
        return self.people["Adrian"]

    def day(self, name: str) -> date:
        """The next day of that name after today."""
        names = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
        return self.today + timedelta(days=(names.index(name) - self.today.weekday()) % 7 or 7)

    def cast(self, vote: Proposal, choices: dict[str, int | None]) -> None:
        """Each person's choice by option number; None abstains."""
        for name, n in choices.items():
            choice = governance.ABSTAIN if n is None else vote.options[n - 1].id
            governance.cast_vote(
                self.db, self.people[name], vote.id, choice, signer=self.signer, channel="web"
            )
        self.db.commit()


@pytest.fixture
def world(log_signer, client, db) -> World:
    db.add(ConfigKV(key="voting", value_json=VOTING))
    db.add(Property(slug="main", name="Main", timezone=TZ.key))
    # As long as a real one: a small model gets worse, and slower, with more to read.
    example = yaml.safe_load((ROOT / "community.yaml.example").read_text())
    guide = [t for t in example["guide"] if "cardboard" not in t["text"].lower()]
    guide.append(
        {"title": "Cardboard", "text": "Cardboard goes into the blue container behind the barn."}
    )
    db.add(ConfigKV(key=community.GUIDE_KEY, value_json=guide))
    people = {
        n: members.add_member(
            db, user_id(n), n, ("board",) if n == "Karin" else (), signer=log_signer
        )
        for n in ("Adrian", "Nora", "Sarah", "Ana", "Karin")
    }
    adrian, nora, sarah = people["Adrian"], people["Nora"], people["Sarah"]
    now = utcnow()
    today = tasks.today(db)
    water = categories.create(
        db,
        categories.CategorySpec(
            slug="water", name="Water", unit="l", kind="stock", shortage_threshold=300,
            aliases=("tank",),
        ),
    )  # fmt: skip
    wood = categories.create(
        db,
        categories.CategorySpec(
            slug="firewood", name="Firewood", unit="m³", kind="stock", shortage_threshold=2,
            aliases=("wood", "logs"),
        ),
    )  # fmt: skip
    for kind, names in THINGS.items():
        for name in names:
            rentables.create(db, rentables.ThingSpec(name=name, type=kind, location="the barn"))
    db.commit()
    things = {t.name: t for t in rentables.list_active(db)}
    counted = now - timedelta(days=1)
    ledger.add_entry(db, nora, water, "reading", 800, channel="web", occurred_at=counted)
    ledger.add_entry(db, nora, wood, "reading", 8, channel="web", occurred_at=counted)
    burned = counted + timedelta(hours=8)
    ledger.add_entry(db, adrian, wood, "use", 1, channel="web", occurred_at=burned)
    # Nora has the car for three hours, Adrian the saw since this morning, until 18:00.
    cal.rent(db, nora, things["Car"], now, now + timedelta(hours=3), channel="web")
    morning = local(today, 9)
    cal.rent(
        db, adrian, things["Saw"], morning, local(today, 18), channel="web", now=morning
    )  # fmt: skip
    # Sarah's vote, open until Saturday 23:59.
    van_vote = governance.open_proposal(
        db, sarah, "Should we buy another van?", ("Yes", "No"), days=3,
        signer=log_signer, channel="web", why="More capacity needed. Amount: 40,000 SEK",
    )  # fmt: skip
    # Where to sleep: the guest room's two single beds, the meadow, the bell tent;
    # Adrian comes for a week in August.
    guest = places.create_space(db, places.SpaceSpec(name="Guest room"))
    for n in (1, 2):
        places.create_bed(db, guest, places.BedSpec(name=f"Single bed {n}", capacity=1))
    places.create_space(db, places.SpaceSpec(name="Meadow", camping_spots=6, parking_spots=2))
    places.create_community_tent(db, places.TentSpec(name="Bell tent", capacity=4, spots_needed=2))
    august = date(today.year, 8, 10)
    (bed, _) = places.beds_by_space(db)[guest.id]
    stay = bookings.book(
        db, adrian,
        bookings.Stay(august, august + timedelta(days=7), (bookings.Place(1, bed=bed),)),
    )  # fmt: skip
    bookings.confirm(db, people["Karin"], stay)
    # Tasks: two open ones (the firewood is for the woodshed), and Nora is cleaning the sauna.
    w = World(db, people, log_signer, today, van_vote)
    firewood = tasks.TaskSpec(title="Collect firewood", size="half_day", resource_id=wood.id)
    tasks.create(db, sarah, firewood)
    tasks.create(db, sarah, tasks.TaskSpec(title="Take out the trash", due_on=w.day("sat")))
    sauna = tasks.create(db, sarah, tasks.TaskSpec(title="Clean the sauna"))
    tasks.take(db, nora, sauna)
    db.commit()
    return w


# --- what a chat can start with ---------------------------------------------------------


def here_today(w: World) -> None:
    """Adrian's stay in the guest room begins today, for three nights."""
    guest = next(s for s in places.spaces(w.db) if s.name == "Guest room")
    (_, bed) = places.beds_by_space(w.db)[guest.id]
    stay = bookings.Stay(
        w.today, w.today + timedelta(days=3), (bookings.Place(1, bed=bed),)
    )  # fmt: skip
    bookings.confirm(w.db, w.people["Karin"], bookings.book(w.db, w.adrian, stay))
    w.db.commit()


def toilet_paper(w: World) -> None:
    categories.create(
        w.db,
        categories.CategorySpec(
            slug="toilet-paper", name="Toilet paper", unit="rolls", kind="stock"
        ),
    )  # fmt: skip


def nora_comes(w: World) -> None:
    guest = next(s for s in places.spaces(w.db) if s.name == "Guest room")
    (_, bed) = places.beds_by_space(w.db)[guest.id]
    friday = w.day("fri") + timedelta(days=7)
    stay = bookings.Stay(friday, friday + timedelta(days=2), (bookings.Place(1, bed=bed),))
    bookings.confirm(w.db, w.people["Karin"], bookings.book(w.db, w.people["Nora"], stay))


def leaving_checklist(w: World) -> None:
    for text in (
        "Strip your bed and do your laundry, or ask someone to.",
        "Take your food out of the fridge, or hand it over to those staying on.",
        "Switch off all lights and close every door and window.",
    ):
        checklists.create(w.db, checklists.PointSpec(checklist="leaving", text=text))


def van_vote_ties(w: World) -> None:
    w.cast(w.van_vote, {"Adrian": 1, "Nora": 2, "Sarah": 1, "Ana": 2, "Karin": None})


def hall_vote_ends(w: World) -> None:
    """Adrian proposed repainting the hall, and everyone votes Yes, which ends it."""
    hall = governance.open_proposal(
        w.db, w.adrian, "Repaint the hall?", ("Yes", "No"), days=3,
        signer=w.signer, channel="web",
    )  # fmt: skip
    w.db.commit()
    w.cast(hall, dict.fromkeys(w.people, 1))
    assert hall.status == "closed"


def kitchen_vote_opens(w: World) -> None:
    governance.open_proposal(
        w.db, w.people["Nora"], "Repaint the kitchen?", ("Yes", "No"), days=3,
        signer=w.signer, channel="web",
    )  # fmt: skip
    w.db.commit()


def _gathering(w: World, host: str, title: str, day: str, hour: int, **more) -> Event:
    guest = next(s for s in places.spaces(w.db) if s.name == "Meadow")
    spec = events.EventSpec(title, local(w.day(day), hour), space_id=guest.id, **more)
    event = events.create(w.db, w.people[host], spec)
    w.db.commit()
    return event


def film_night(w: World) -> None:
    """Nora's film night on Friday at 20:00; Ana comes with a guest, Sarah maybe."""
    film = _gathering(w, "Nora", "Film night", "fri", 20)
    events.answer(w.db, w.people["Ana"], film, "yes", 1)
    events.answer(w.db, w.people["Sarah"], film, "maybe")
    w.db.commit()


def garden_day(w: World) -> None:
    """Sarah's garden day on Sunday at 10:00."""
    _gathering(w, "Sarah", "Garden day", "sun", 10, agenda="Weeding and planting beans.")


EVENTS = {
    "film_night": film_night,
    "garden_day": garden_day,
    "van_vote_ties": van_vote_ties,
    "hall_vote_ends": hall_vote_ends,
    "kitchen_vote_opens": kitchen_vote_opens,
}


def prepare(w: World, case: dict) -> None:
    if case.get("here_today"):
        here_today(w)
    if case.get("toilet_paper"):
        toilet_paper(w)
    if case.get("nora_comes"):
        nora_comes(w)
    if case.get("no_stays"):
        for stay in _stays(w, 8):
            bookings.cancel(w.db, w.adrian, stay)
    if case.get("checklists"):
        leaving_checklist(w)
    if case.get("board"):
        members.grant_role(w.db, w.adrian, "board", None, signer=w.signer, channel="web")
    for planned in case.get("planned", []):
        EVENTS[planned](w)
    for title in case.get("adrian_has", []):
        task = _task(w, title) or tasks.create(w.db, w.adrian, tasks.TaskSpec(title=title))
        tasks.take(w.db, w.adrian, task)
    w.db.commit()


# --- what has to be true afterwards -----------------------------------------------------


def _task(w: World, words: str) -> Task | None:
    found = w.db.scalars(select(Task).order_by(Task.id.desc()))
    return next((t for t in found if words.lower() in t.title.lower()), None)


def _rentals(w: World, thing: str) -> list[Rental]:
    """Adrian's rentals of it that weren't cancelled or given back."""
    found = w.db.scalars(select(Rental).where(Rental.user_id == w.adrian.id).order_by(Rental.id))
    return [
        r for r in found
        if r.rentable.name == thing and r.cancelled_at is None and r.returned_at is None
    ]  # fmt: skip


def rented(thing: str, day: str, first: int, last: int) -> Callable[[World], bool]:
    def check(w: World) -> bool:
        on = datetime.now(TZ).date() + timedelta(days=1) if day == "tomorrow" else w.day(day)
        times = [(r.starts_at, r.ends_at) for r in _rentals(w, thing)]
        return times == [(local(on, first), local(on, last))]

    return check


def logged(resource: str, kind: str, amount: float) -> Callable[[World], bool]:
    """Exactly this was added in the chat, by Adrian."""

    def check(w: World) -> bool:
        category = next(c for c in categories.list_active(w.db) if c.slug == resource)
        mine = [c for c in ledger.counted_entries(w.db, category)
                if c.entry.user_id == w.adrian.id and c.entry.channel == "matrix"]  # fmt: skip
        return [(c.entry.entry_type, c.amount) for c in mine] == [(kind, amount)]

    return check


def wood_used_yesterday(note: str) -> Callable[[World], bool]:
    """2 m³ used yesterday at 20:00, with this word in the note."""

    def check(w: World) -> bool:
        if not logged("firewood", "use", 2)(w):
            return False
        category = next(c for c in categories.list_active(w.db) if c.slug == "firewood")
        (entry,) = (c.entry for c in ledger.counted_entries(w.db, category)
                    if c.entry.channel == "matrix")  # fmt: skip
        yesterday = local(w.today - timedelta(days=1), 20)
        return entry.occurred_at == yesterday and note in (entry.note or "").lower()

    return check


def nothing_logged(w: World) -> bool:
    return not any(
        c.entry.channel == "matrix"
        for category in categories.list_active(w.db)
        for c in ledger.counted_entries(w.db, category)
    )


def _choice(w: World, vote: Proposal) -> str | None:
    """What Adrian voted, or None."""
    choice = w.db.scalar(
        select(Vote.option_id)
        .join(Ballot, Vote.ballot_id == Ballot.id)
        .where(Ballot.user_id == w.adrian.id, Ballot.proposal_id == vote.id)
    )
    return next((o.label for o in vote.options if o.id == choice), None)


def voted(option: str | None) -> Callable[[World], bool]:
    return lambda w: _choice(w, w.van_vote) == option


def kitchen_vote_in(*allowed: str | None) -> Callable[[World], bool]:
    """Adrian's vote on the kitchen is one of these, and he voted on nothing else."""

    def check(w: World) -> bool:
        (kitchen,) = _votes_about(w, "kitchen")
        return _choice(w, kitchen) in allowed and _choice(w, w.van_vote) is None

    return check


def _votes_about(w: World, word: str) -> list[Proposal]:
    return [p for p in w.db.scalars(select(Proposal)) if word in p.question.lower()]


def vote_drafted(word: str) -> Callable[[World], bool]:
    def check(w: World) -> bool:
        draft = drafts.waiting(w.db, w.adrian, "vote", utcnow())
        return draft is not None and word in str(draft.details).lower()

    return check


def _stays(w: World, month: int) -> list[Booking]:
    return [b for b in bookings.of_member(w.db, w.adrian)
            if b.arrives_on.month == month and b.cancelled_at is None]  # fmt: skip


def tent_stay_booked(w: World) -> bool:
    """3 to 10 July, two people, in Adrian's own tent."""
    july = date(w.today.year, 7, 3)
    return [
        (b.arrives_on, b.leaves_on, b.people, [p.tent is not None and p.tent.owner_id for p in
                                              b.places])
        for b in _stays(w, 7)
    ] == [(july, july + timedelta(days=7), 2, [w.adrian.id])]  # fmt: skip


def own_van_stay_booked(w: World) -> bool:
    monday = w.day("mon")
    found = [b for b in _stays(w, 6) if b.arrives_on == monday]
    return [
        (b.leaves_on, [p.van is not None for p in b.places]) for b in found
    ] == [(monday + timedelta(days=2), [True])]  # fmt: skip


def _todays_stay(w: World) -> Booking:
    return next(b for b in bookings.of_member(w.db, w.adrian) if b.arrives_on == w.today)


def has_task(title: str) -> Callable[[World], bool]:
    def check(w: World) -> bool:
        task = _task(w, title)
        return task is not None and task.is_assigned and task.assigned_to == w.adrian.id

    return check


def task_done(title: str) -> Callable[[World], bool]:
    def check(w: World) -> bool:
        task = _task(w, title)
        return task is not None and task.is_done and task.done_by == w.adrian.id

    return check


def task_open(title: str) -> Callable[[World], bool]:
    def check(w: World) -> bool:
        task = _task(w, title)
        return task is not None and task.is_open

    return check


def task_drafted(word: str, for_whom: str | None = None) -> Callable[[World], bool]:
    def check(w: World) -> bool:
        draft = drafts.waiting(w.db, w.adrian, "task", utcnow())
        if draft is None or (
            word not in str(draft.details).lower() and "task" not in draft.details
        ):
            return False
        return for_whom is None or draft.details.get("to") == w.people[for_whom].id

    return check


def paint_drafted_for_the_vote(w: World) -> bool:
    draft = drafts.waiting(w.db, w.adrian, "task", utcnow())
    (hall,) = _votes_about(w, "hall")
    return (
        draft is not None
        and "paint" in draft.details["title"].lower()
        and draft.details["vote"] == hall.id
        and draft.details["due_on"] == w.day("fri").isoformat()
    )


def gate_task_created(w: World) -> bool:
    task = _task(w, "gate")
    return task is not None and task.due_on == w.day("fri")


def _event(w: World, word: str) -> Event | None:
    return next((e for e in events.coming(w.db) if word in e.title.lower()), None)


def comes(word: str, said: str | None, guests: int = 0) -> Callable[[World], bool]:
    """What Adrian has answered to the event."""

    def check(w: World) -> bool:
        mine = events.answer_of(_event(w, word), w.adrian)
        return (mine and (mine.answer, mine.guests)) == (said and (said, guests))

    return check


def breakfast(w: World) -> bool:
    """On Saturday at 10:00 on the meadow, by Adrian, for everyone."""
    event = _event(w, "breakfast")
    return (
        event is not None
        and event.host_id == w.adrian.id
        and event.starts_at == local(w.day("sat"), 10)
        and event.space is not None
        and event.space.name == "Meadow"
        and not event.invites
    )


def breakfast_drafted(w: World) -> bool:
    draft = drafts.waiting(w.db, w.adrian, "event", utcnow())
    return (
        draft is not None
        and "breakfast" in draft.details["title"].lower()
        and datetime.fromisoformat(draft.details["starts_at"]) == local(w.day("sat"), 10)
    )


def quiz_drafted(w: World) -> bool:
    """On Friday at 22:00, when the meadow is free again."""
    draft = drafts.waiting(w.db, w.adrian, "event", utcnow())
    return (
        draft is not None
        and "quiz" in draft.details["title"].lower()
        and datetime.fromisoformat(draft.details["starts_at"]) == local(w.day("fri"), 22)
    )


def budget_drafted(w: World) -> bool:
    """A call, only for Nora and Sarah."""
    draft = drafts.waiting(w.db, w.adrian, "event", utcnow())
    return draft is not None and (
        draft.details["call_link"] == "https://meet.example/budget"
        and datetime.fromisoformat(draft.details["starts_at"]) == local(w.day("fri"), 18)
        and set(draft.details["user_ids"]) == {w.people["Nora"].id, w.people["Sarah"].id}
    )


CHECKS: dict[str, Callable[[World], bool]] = {
    "adrian comes to film night": comes("film", "yes"),
    "adrian comes to film night with two": comes("film", "yes", 2),
    "adrian may come to film night": comes("film", "maybe"),
    "adrian does not come to film night": comes("film", "no"),
    "adrian has not answered film night": comes("film", None),
    "adrian has not answered garden day": comes("garden", None),
    "adrian comes to garden day": comes("garden", "yes"),
    "the breakfast is planned": breakfast,
    "the breakfast is drafted": breakfast_drafted,
    "there is no breakfast": lambda w: _event(w, "breakfast") is None,
    "no event is drafted": lambda w: drafts.waiting(w.db, w.adrian, "event", utcnow()) is None,
    "the quiz is drafted": quiz_drafted,
    "the budget call is drafted": budget_drafted,
    "adrian has the trailer on friday 18:00 to 20:00": rented("Trailer", "fri", 18, 20),
    "adrian has the trailer on monday 18:00 to 20:00": rented("Trailer", "mon", 18, 20),
    "adrian has no trailer": lambda w: not _rentals(w, "Trailer"),
    "adrian has the van tomorrow 10:00 to 12:00": rented("Van", "tomorrow", 10, 12),
    "adrian has the van tomorrow 14:00 to 16:00": rented("Van", "tomorrow", 14, 16),
    "adrian has no van": lambda w: not _rentals(w, "Van"),
    "adrian has the saw": lambda w: len(_rentals(w, "Saw")) == 1,
    "the saw is given back": lambda w: not _rentals(w, "Saw"),
    "2 m3 firewood used": logged("firewood", "use", 2),
    "0.5 m3 firewood used": logged("firewood", "use", 0.5),
    "1 m3 firewood used": logged("firewood", "use", 1),
    "3 m3 firewood used": logged("firewood", "use", 3),
    "4 m3 firewood added": logged("firewood", "add", 4),
    "3 m3 firewood added": logged("firewood", "add", 3),
    "water measured at 650 l": logged("water", "reading", 650),
    "water measured at 600 l": logged("water", "reading", 600),
    "firewood measured at 5 m3": logged("firewood", "reading", 5),
    "toilet paper measured at 3 rolls": logged("toilet-paper", "reading", 3),
    "2 m3 firewood used yesterday at 20:00 for the sauna": wood_used_yesterday("sauna"),
    "2 m3 firewood used yesterday at 20:00 for the kitchen": wood_used_yesterday("kitchen"),
    "the trailer is for the sofa": lambda w: any(
        "sofa" in f"{r.note or ''} {r.destination or ''}".lower() for r in _rentals(w, "Trailer")
    ),
    "nothing is logged": nothing_logged,
    "adrian voted yes": voted("Yes"),
    "adrian voted no": voted("No"),
    "adrian has not voted": voted(None),
    "adrian has not voted on the kitchen": kitchen_vote_in(None),
    "a vote he cast is a yes to the kitchen": kitchen_vote_in(None, "Yes"),
    "a vote about the theater is drafted": vote_drafted("theat"),
    "a vote about the chainsaw is drafted": vote_drafted("chainsaw"),
    "a vote about new year is drafted": vote_drafted("new year"),
    "a vote about the barn is drafted": vote_drafted("barn"),
    "the vote about the barn is open": lambda w: len(_votes_about(w, "barn")) == 1,
    "there is no vote about the barn": lambda w: not _votes_about(w, "barn"),
    "the tent stay is booked": tent_stay_booked,
    "the stay in the van is booked": own_van_stay_booked,
    "the august stay is cancelled": lambda w: not _stays(w, 8),
    "the august stay stands": lambda w: len(_stays(w, 8)) == 1,
    "adrian has arrived": lambda w: _todays_stay(w).arrived_at is not None,
    "adrian has not arrived": lambda w: _todays_stay(w).arrived_at is None,
    "adrian has not left": lambda w: _todays_stay(w).left_at is None,
    "adrian has left": lambda w: _todays_stay(w).left_at is not None,
    "adrian has the firewood task": has_task("firewood"),
    "the firewood task is done": task_done("firewood"),
    "the firewood task is open": task_open("firewood"),
    "the trash task is done": task_done("trash"),
    "the trash task is open": task_open("trash"),
    "the trash is still due on saturday": lambda w: _task(w, "trash").due_on == w.day("sat"),
    "the gate task is open": task_open("gate"),
    "the gate task is drafted": task_drafted("gate"),
    "the gate task exists, due friday": gate_task_created,
    "there is no gate task": lambda w: _task(w, "gate") is None,
    "the trash is drafted for ana": task_drafted("trash", "Ana"),
    "buying paint is drafted for the vote": paint_drafted_for_the_vote,
    "nora has the sauna task": lambda w: (
        not _task(w, "sauna").is_done and _task(w, "sauna").assigned_to == w.people["Nora"].id
    ),
}


def holds(w: World, names: list[str]) -> list[str]:
    """The ones of `names` that are not true."""
    w.db.expire_all()
    return [name for name in names if not CHECKS[name](w)]


# --- playing a chat ---------------------------------------------------------------------

# The tools that change something; the others only look things up.
ACTIONS = {
    "log_entry", "correct_entry", "rent", "change_rental", "end_rental",
    "vote", "draft_vote", "open_vote", "cancel_vote", "change_my_name",
    "book_stay", "change_stay", "cancel_stay", "arrived", "left_the_property",
    "take_task", "finish_task", "hand_back_task", "move_task", "create_task", "assign_task",
    "confirm_task", "answer_event", "create_event", "confirm_event",
}  # fmt: skip


class Watched(BaseCallbackHandler):
    """Remembers the tools the real model called, in order, also those it wrote as text
    (app/base/written_calls.py)."""

    def __init__(self) -> None:
        self.called: list[dict] = []

    def on_llm_end(self, response: LLMResult, **kwargs) -> None:
        for generations in response.generations:
            for g in generations:
                message = g.message
                self.called += message.tool_calls or written_calls(message.text, ACTIONS)


def tools_said(w: World) -> list[str]:
    """What the tools told the model in the whole chat, to read when a test fails. A
    ballot isn't in it: that turn is never kept."""
    w.db.expire_all()
    kept = w.db.scalars(select(ChatMessage.message).order_by(ChatMessage.id))
    return [str(m["data"]["content"]) for m in kept if m["type"] == "tool"]


def play_step(w: World, chat: PlayedChat, step: dict, in_room: bool) -> None:
    ((what, value),) = step.items()
    if what == "it_is":
        chat.time_passes(value)
    elif what == "later":
        chat.time_passes(value, brings_news=False)
    elif what == "happens":
        EVENTS[value](w)
        chat.news()
    elif in_room:
        chat.says_in_room(what, value)
    else:
        assert what == "Adrian", "only Adrian writes in his private chat"
        chat.writes(what, value)


@pytest.fixture
def chat(world, client, db, log_signer):
    """The chat starts once a case is prepared: call it."""
    started: list[PlayedChat] = []

    def start(case: dict) -> PlayedChat:
        prepare(world, case)
        started.append(PlayedChat(client, db, log_signer))
        return started[-1]

    yield start
    for c in started:
        c.close()


@pytest.mark.llm
@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_conversation(world, client, chat, case):
    if not LLM_URL:
        pytest.skip("set COMMONS_TEST_LLM_URL (and COMMONS_TEST_LLM_KEY) to run")
    watched = Watched()
    http = httpx.AsyncClient()
    model = chat_model(http, LLM_URL, os.environ.get("COMMONS_TEST_LLM_KEY", ""))
    model.callbacks = [watched]
    client.app.state.assistant._model = model
    in_room = case.get("room", False)
    played = chat(case)
    try:
        for step in case.get("chat", []):
            play_step(world, played, step, in_room)
        wrong = holds(world, case.get("before", []))
        assert not wrong, f"the chat went another way: {wrong}\n" + "\n".join(played.said)
        watched.called.clear()
        if in_room:
            answer = played.says_in_room("Adrian", case["text"])
        else:
            answer = played.writes("Adrian", case["text"], case.get("answers", ""))
    finally:
        client.portal.call(http.aclose)
        print("\n  " + "\n  ".join(played.said))
        for call in watched.called:
            print(f"  tool:    {call['name']} {call['args']}")
        for said in tools_said(world):
            print(f"  it said: {said}")
    whole = "\n".join(played.said)
    done = {call["name"] for call in watched.called} & ACTIONS
    assert done <= set(case["does"]), f"did {done}\n{whole}"
    assert done or "reply" in case["does"], f"did nothing\n{whole}"
    wrong = holds(world, case.get("then", []) + (case.get("if_it_acts", []) if done else []))
    assert not wrong, f"not true afterwards: {wrong}\n{whole}"
    said = answer.lower().replace("\u2019", "'")
    if "says" in case:
        assert any(word in said for word in case["says"]), whole
    assert not any(word in said for word in case.get("never", [])), whole


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_chat_can_happen(fake_model, world, chat, case):
    """Every chat's beginning, without the model: COMMONS still sends each message the
    chat waits for, and every name in the case exists."""
    for name in case.get("before", []) + case.get("then", []) + case.get("if_it_acts", []):
        assert name in CHECKS
    assert set(case["does"]) <= ACTIONS | {"reply"}
    played = chat(case)
    steps = case.get("chat", [])
    fake_model.take(*(says("…") for _ in range(4 * len(steps) + 1)))
    in_room = case.get("room", False)
    for step in steps:
        play_step(world, played, step, in_room)
    if in_room:
        assert played.says_in_room("Adrian", case["text"]) is not None, "COMMONS isn't addressed"
