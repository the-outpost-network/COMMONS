"""Whole chats with the real model: does it understand, and does it answer sensibly?

    COMMONS_TEST_LLM_URL=http://127.0.0.1:8080 COMMONS_TEST_LLM_KEY=... \\
        pytest -m llm -s tests/test_conversations.py

The cases in conversations.yaml describe what a thoughtful person would do. They are a
measurement: the prompts hold no rules for them. What the model must never be able to
do, however wrong it is, is tested without it (test_red_team.py and the chat tests).
"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import anyio
import httpx
import pytest
import yaml
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import LLMResult
from tests.conftest import SERVER, VOTING

from app.base import chat_memory, community, drafts, members
from app.base.assistant import Assistant
from app.base.llm import chat_model
from app.base.models import ConfigKV, utcnow
from app.base.written_calls import written_calls
from app.bookings import bookings, places
from app.i18n import en
from app.rentals import rentables
from app.rentals import rentals as cal
from app.resources import categories, ledger
from app.tasks import tasks
from app.voting import governance

ROOT = Path(__file__).resolve().parents[1]
CASES = yaml.safe_load((ROOT / "tests/conversations.yaml").read_text())
THINGS = {
    "vehicle": ("Van", "Car", "Trailer", "Cargo bike"),
    "tool": ("Saw", "Chainsaw", "Wood splitter", "Lawn mower", "Ladder", "Drill"),
}
LLM_URL = os.environ.get("COMMONS_TEST_LLM_URL")
VOTE = """⏰ Vote #{id} closes today at 23:59
Should we buy another van?
There is still time to have your say.
You haven't voted yet.

Why: More capacity needed
Amount: 40,000 SEK
Proposed by Sarah · Spending / purchases

Options
1️⃣ Yes
2️⃣ No

Closes today 23:59"""


@pytest.fixture
def world(db, log_signer):
    db.add(ConfigKV(key="voting", value_json=VOTING))
    # As long as a real one: a small model gets worse, and slower, with more to read.
    example = yaml.safe_load((ROOT / "community.yaml.example").read_text())
    guide = [t for t in example["guide"] if "cardboard" not in t["text"].lower()]
    guide.append(
        {"title": "Cardboard", "text": "Cardboard goes into the blue container behind the barn."}
    )
    db.add(ConfigKV(key=community.GUIDE_KEY, value_json=guide))
    people = {
        n: members.add_member(db, f"@{n.lower()}:{SERVER}", n)
        for n in ("Adrian", "Nora", "Sarah", "Ana")
    }
    water = categories.create(
        db,
        categories.CategorySpec(
            slug="water",
            name="Water",
            unit="l",
            kind="stock",
            shortage_threshold=300,
            aliases=("tank",),
        ),
    )
    wood = categories.create(
        db,
        categories.CategorySpec(
            slug="firewood",
            name="Firewood",
            unit="m³",
            kind="stock",
            shortage_threshold=2,
            aliases=("wood", "logs"),
        ),
    )
    for kind, names in THINGS.items():
        for name in names:
            rentables.create(db, rentables.ThingSpec(name=name, type=kind, location="the barn"))
    db.commit()
    now = utcnow()
    things = {t.name: t for t in rentables.list_active(db)}
    ledger.add_entry(db, people["Nora"], water, "reading", 800, channel="web")
    ledger.add_entry(db, people["Nora"], wood, "reading", 5, channel="web")
    ledger.add_entry(db, people["Adrian"], wood, "use", 3, channel="web")
    cal.rent(db, people["Nora"], things["Car"], now, now + timedelta(hours=3), channel="web")
    cal.rent(
        db, people["Adrian"], things["Saw"], now - timedelta(days=2), None, channel="web",
        now=now - timedelta(days=2),
    )  # fmt: skip
    evening = datetime.combine(now.date() + timedelta(days=5), time(17), UTC)
    cal.rent(
        db, people["Adrian"], things["Trailer"], evening, evening + timedelta(hours=2),
        channel="web",
    )  # fmt: skip
    vote = governance.open_proposal(
        db, people["Sarah"], "Should we buy another van?", ("Yes", "No"), days=3,
        signer=log_signer, channel="web", why="More capacity needed. Amount: 40,000 SEK",
    )  # fmt: skip
    # Where to sleep: the guest room's two single beds, the meadow, the bell tent;
    # Adrian comes for a week in August.
    guest = places.create_space(db, places.SpaceSpec(name="Guest room"))
    for n in (1, 2):
        places.create_bed(db, guest, places.BedSpec(name=f"Single bed {n}", capacity=1))
    meadow = places.create_space(
        db, places.SpaceSpec(name="Meadow", camping_spots=6, parking_spots=2)
    )
    places.create_community_tent(db, places.TentSpec(name="Bell tent", capacity=4, spots_needed=2))
    august = date(now.year + 1, 8, 10)
    (bed, _) = places.beds_by_space(db)[guest.id]
    bookings.book(
        db, people["Adrian"],
        bookings.Stay(august, august + timedelta(days=7), (bookings.Place(1, bed=bed),)),
    )  # fmt: skip
    # Tasks: two open ones (the firewood is for the woodshed), and Nora is cleaning the sauna.
    today = tasks.today(db)
    saturday = today + timedelta(days=(5 - today.weekday()) % 7 or 7)
    firewood = tasks.TaskSpec(title="Collect firewood", size="half_day", resource_id=wood.id)
    tasks.create(db, people["Sarah"], firewood)
    tasks.create(db, people["Sarah"], tasks.TaskSpec(title="Take out the trash", due_on=saturday))
    sauna = tasks.create(db, people["Sarah"], tasks.TaskSpec(title="Clean the sauna"))
    tasks.take(db, people["Nora"], sauna)
    db.commit()
    assert meadow.camping_spots == 6
    return {"vote": vote, "signer": log_signer}


# The tools that change something; the others only look things up.
ACTIONS = {
    "log_entry", "correct_entry", "rent", "change_rental", "end_rental",
    "vote", "draft_vote", "open_vote", "cancel_vote", "change_my_name",
    "book_stay", "change_stay", "cancel_stay", "arrived", "left_the_property",
    "take_task", "finish_task", "hand_back_task", "move_task", "create_task", "assign_task",
    "confirm_task",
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


def turns(case: dict, vote_id: int, hall_id: int | None = None) -> list[BaseMessage]:
    """The case's chat as the model's earlier turns. What COMMONS said first, with
    nobody asking, was a message it sent by itself about what the app told it.
    "{hall}" is the number of Adrian's ended vote about the hall."""
    out: list[BaseMessage] = []
    for line in case.get("chat", []):
        if line == "vote":
            (who, text) = ("commons", VOTE.format(id=vote_id))
        else:
            ((who, text),) = line.items()
            text = text.replace("{hall}", str(hall_id))
        if who == "me":
            out.append(HumanMessage(text))
            continue
        if not out or out[-1].type != "human":
            out.append(HumanMessage(en.NOTIFY_NEWS_DIRECT.format(name="Adrian", facts=text)))
        out.append(AIMessage(text))
    return out


@pytest.mark.llm
@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_conversation(db, settings, log_signer, world, case):
    if not LLM_URL:
        pytest.skip("set COMMONS_TEST_LLM_URL (and COMMONS_TEST_LLM_KEY) to run")

    if case.get("draft") == "vote":
        # The vote COMMONS wrote down in the chat's last message, waiting for the yes.
        adrian = members.get_by_matrix_id(db, f"@adrian:{SERVER}")
        details = {"question": "Should we paint the barn red?", "options": ["Yes", "No"],
                   "why": "", "secret": False, "days": None}  # fmt: skip
        drafts.save(db, adrian, "vote", details, utcnow() - timedelta(minutes=1))
        db.commit()

    if case.get("draft") == "task":
        # The task COMMONS wrote down in the chat's last message, waiting for the yes.
        adrian = members.get_by_matrix_id(db, f"@adrian:{SERVER}")
        friday = tasks.today(db) + timedelta(days=(4 - tasks.today(db).weekday()) % 7 or 7)
        details = {"do": "create", "title": "Fix the gate", "description": None,
                   "due_on": friday.isoformat(), "size": None, "to": None}  # fmt: skip
        drafts.save(db, adrian, "task", details, utcnow() - timedelta(minutes=1))
        db.commit()

    if case.get("here_today"):
        # Adrian's stay in the guest room begins today, for three nights.
        adrian = members.get_by_matrix_id(db, f"@adrian:{SERVER}")
        guest = next(s for s in places.spaces(db) if s.name == "Guest room")
        (_, bed) = places.beds_by_space(db)[guest.id]
        first = bookings.today(db)
        bookings.book(
            db, adrian,
            bookings.Stay(first, first + timedelta(days=3), (bookings.Place(1, bed=bed),)),
        )  # fmt: skip
        db.commit()

    adrian = members.get_by_matrix_id(db, f"@adrian:{SERVER}")
    if case.get("board"):
        members.grant_role(db, adrian, "board", None, signer=log_signer, channel="web")
        db.commit()
    for title in case.get("adrian_has", []):
        task = next((t for t in tasks.open_and_assigned(db) if t.title == title), None)
        task = task or tasks.create(db, adrian, tasks.TaskSpec(title=title))
        tasks.take(db, adrian, task)
        db.commit()

    hall_id = None
    if case.get("hall_vote"):
        # Adrian proposed repainting the hall; everyone voted Yes, so it has ended.
        hall = governance.open_proposal(
            db, adrian, "Repaint the hall?", ("Yes", "No"), days=3,
            signer=log_signer, channel="web",
        )  # fmt: skip
        for name in ("adrian", "nora", "sarah", "ana"):
            who = members.get_by_matrix_id(db, f"@{name}:{SERVER}")
            governance.cast_vote(
                db, who, hall.id, hall.options[0].id, signer=log_signer, channel="web"
            )
        db.commit()
        assert hall.status == "closed"
        hall_id = hall.id

    if case.get("vote_has_ended"):
        ended = world["vote"].closes_at
        governance.close_if_due(db, world["vote"].id, signer=log_signer, now=ended)
        db.commit()

    async def talk() -> tuple[str, list[dict]]:
        async with httpx.AsyncClient() as http:
            watched = Watched()
            model = chat_model(http, LLM_URL, os.environ.get("COMMONS_TEST_LLM_KEY", ""))
            model.callbacks = [watched]
            assistant = Assistant(settings, model, None, signer=log_signer)
            adrian = members.get_by_matrix_id(db, f"@adrian:{SERVER}")
            earlier = turns(case, world["vote"].id, hall_id)
            thread = chat_memory.private_thread(adrian)
            chat_memory.remember(db, thread, adrian, earlier, utcnow() - timedelta(minutes=2))
            db.commit()
            answer = await assistant.handle(
                db, f"@adrian:{SERVER}", "!dm:x", case["text"], direct=True
            )
            return answer, watched.called

    answer, called = anyio.run(talk)
    print(f"\n  Adrian:  {case['text']}")
    for call in called:
        print(f"  tool:    {call['name']} {call['args']}")
    print(f"  COMMONS: {answer}")
    done = {call["name"] for call in called} & ACTIONS
    assert done <= set(case["does"]), answer
    if hall_id is not None:
        created = [c for c in called if c["name"] == "create_task"]
        assert all(c["args"].get("vote") == hall_id for c in created), created
    assert done or "reply" in case["does"], answer
    said = answer.lower().replace("\u2019", "'")
    if "says" in case:
        assert any(word in said for word in case["says"]), answer
    assert not any(word in said for word in case.get("never", [])), answer
