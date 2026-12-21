"""Votes in Matrix: listing, ballots in a direct chat, and the bot's vote messages."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import anyio
import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from tests.conftest import INTERNAL_TOKEN, SERVER, VOTING, says, votes_cast

from app.base import members
from app.base.community import Voting
from app.base.models import ConfigKV
from app.i18n import en
from app.notifications import outbox as chat_outbox
from app.notifications.models import Notification
from app.voting import governance, vote_chat
from bot.notify import MAX_TRIES, Notifier

TZ = ZoneInfo("Europe/Stockholm")
ANNA = f"@anna:{SERVER}"
BEN = f"@ben:{SERVER}"
CARA = f"@cara:{SERVER}"
BOT = f"@commons:{SERVER}"
ROOM = f"!dm:{SERVER}"
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}


@pytest.fixture
def people(db, log_signer):
    db.add(ConfigKV(key="voting", value_json=VOTING))
    found = {
        name: members.add_member(db, f"@{name}:{SERVER}", name.title(), (), signer=log_signer)
        for name in ("anna", "ben", "cara")
    }
    db.commit()
    return found


def open_vote(db, signer, member, question="Buy a new pump?", **kw):
    p = governance.open_proposal(
        db,
        member,
        question,
        ("Yes", "No"),
        days=3,
        signer=signer,
        channel="web",
        **kw,
    )
    db.commit()
    return p


def ballots(db, member=None):
    return votes_cast(db, member)


FACTS = re.compile(r"What just happened, for [^:]+:\n(.*)\n\nWrite your message to", re.DOTALL)


def facts_in(prompt: str) -> str:
    """What happened, as COMMONS' agent was told it."""
    return FACTS.search(prompt).group(1)


def as_messages(items: list[dict]) -> list[dict]:
    """Each member gets their own message; the same facts for several is one message."""
    out: dict[str, dict] = {}
    for i in items:
        if i["facts"] in out:
            out[i["facts"]]["recipients"] += i["recipients"]
            out[i["facts"]]["ids"].append(i["id"])
        else:
            out[i["facts"]] = {**i, "recipients": list(i["recipients"]), "ids": [i["id"]]}
    return list(out.values())


def outbox(client):
    """The private messages waiting, each written by COMMONS' (fake) agent."""
    model = client.app.state.assistant._model
    r = client.get("/internal/notifications", headers=AUTH)
    assert r.status_code == 200, r.text
    items = []
    for i in r.json()["items"]:
        model.take(says(f"Message {i['id']}"))
        written = client.post(f"/internal/notifications/{i['id']}/text", json={}, headers=AUTH)
        assert written.json()["text"] == f"Message {i['id']}"
        items.append({**i, "facts": facts_in(model.seen[-1][-1].content)})
    return as_messages(items)


def board_member(db, log_signer, member):
    members.grant_role(db, member, "board", None, signer=log_signer, channel="web")
    db.commit()


def cast(db, log_signer, member, p, position):
    choice = governance.ABSTAIN if position is None else p.options[position - 1].id
    governance.cast_vote(db, member, p.id, choice, signer=log_signer, channel="matrix")
    db.commit()


def cancel(db, log_signer, member, p, reason):
    governance.cancel_proposal(db, member, p.id, reason, signer=log_signer, channel="matrix")
    db.commit()


# --- cancelling ------------------------------------------------------------------


# --- messages from the bot -----------------------------------------------------


def test_opening_is_announced_to_everyone_but_the_proposer(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    (item,) = outbox(client)
    assert item["recipients"] == [ANNA, BEN, CARA]  # the proposer gets it too
    assert f"New vote #{p.id}" in item["facts"]
    assert "Buy a new pump?" in item["facts"]
    assert "Proposed by Anna · open vote" in item["facts"]
    assert "or just tell me" in item["facts"]
    assert "1\ufe0f\u20e3 Yes" in item["facts"]


def test_delivered_messages_are_not_sent_again(client, db, log_signer, people):
    open_vote(db, log_signer, people["anna"])
    (item,) = outbox(client)
    for nid in item["ids"]:
        url = f"/internal/notifications/{nid}/delivered"
        assert client.post(url, headers=AUTH).status_code == 200
    assert outbox(client) == []
    assert client.post("/internal/notifications/999/delivered", headers=AUTH).status_code == 404


def test_result_message_comes_from_the_signed_log(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    cast(db, log_signer, people["anna"], p, 1)
    cast(db, log_signer, people["ben"], p, 1)
    cast(db, log_signer, people["cara"], p, None)
    items = outbox(client)
    # The invitation to a finished vote is dropped. Anna proposed it, so her result
    # also asks whether something needs doing now.
    assert [i["recipients"] for i in items] == [[ANNA], [BEN, CARA]]
    for item in items:
        text = item["facts"]
        assert f"Vote #{p.id} closed" in text
        assert "Buy a new pump?" in text
        assert "Decided: Yes · 100 %" in text
        assert "Yes: 2" in text
        assert "No: 0" in text
        assert "Abstained: 1. Turnout: 3 of 3." in text
    asks = en.VOTE_MSG_WHAT_FOLLOWS.format(id=p.id)
    assert asks in items[0]["facts"]
    assert asks not in items[1]["facts"]


def test_cancelled_vote_is_announced(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    members.grant_role(db, people["cara"], "board", None, signer=log_signer, channel="web")
    governance.cancel_proposal(db, people["cara"], p.id, "Duplicate", signer=log_signer,
                               channel="web")  # fmt: skip
    db.commit()
    (item,) = outbox(client)
    assert f"Vote #{p.id} cancelled" in item["facts"]
    assert "Reason: Duplicate" in item["facts"]  # as written; the agent words it


def closing_day(p, hour, minute=0):
    """A local time on the day vote `p` closes."""
    local = p.closes_at.astimezone(TZ)
    return local.replace(hour=hour, minute=minute, second=0, microsecond=0).astimezone(UTC)


def reminders_at(db, when):
    db.expire_all()
    items = []
    for i in chat_outbox.pending(db, now=when, tz=TZ):
        n = db.get(Notification, i["id"])
        items.append({**i, "facts": vote_chat.vote_message(db, n, when, TZ)["facts"]})
    db.commit()
    return [i for i in as_messages(items) if "closes today" in i["facts"]]


def test_reminders_at_9_and_18_on_the_closing_day_for_non_voters(
    app, client, db, log_signer, people
):
    p = open_vote(db, log_signer, people["anna"])
    cast(db, log_signer, people["ben"], p, 1)
    make = app.state.sessionmaker
    assert governance.queue_reminders(make, closing_day(p, 8, 59), TZ) == 0

    morning = closing_day(p, 9)
    assert governance.queue_reminders(make, morning, TZ) == 1
    assert governance.queue_reminders(make, morning, TZ) == 0
    (first,) = reminders_at(db, morning)
    assert f"Vote #{p.id} closes today at 23:59" in first["facts"]
    assert first["recipients"] == [ANNA, CARA]
    for nid in first["ids"]:
        chat_outbox.mark_delivered(db, nid, morning)
    db.commit()

    cast(db, log_signer, people["anna"], p, 2)
    assert governance.queue_reminders(make, closing_day(p, 17, 59), TZ) == 0
    evening = closing_day(p, 18)
    assert governance.queue_reminders(make, evening, TZ) == 1
    assert governance.queue_reminders(make, evening, TZ) == 0
    (second,) = reminders_at(db, evening)
    assert second["recipients"] == [CARA]


def test_no_reminder_for_someone_who_voted_after_it_was_queued(app, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    morning = closing_day(p, 9)
    governance.queue_reminders(app.state.sessionmaker, morning, TZ)
    cast(db, log_signer, people["ben"], p, 1)
    (reminder,) = reminders_at(db, morning)
    assert reminder["recipients"] == [ANNA, CARA]


def test_only_the_latest_reminder_is_queued_after_an_outage(app, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    make = app.state.sessionmaker
    assert governance.queue_reminders(make, closing_day(p, 19), TZ) == 1
    assert len(reminders_at(db, closing_day(p, 19))) == 1


def test_undelivered_morning_reminder_is_replaced(app, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    make = app.state.sessionmaker
    governance.queue_reminders(make, closing_day(p, 9), TZ)
    governance.queue_reminders(make, closing_day(p, 18), TZ)
    assert len(reminders_at(db, closing_day(p, 18))) == 1


@pytest.mark.parametrize(("hour", "minute"), [(22, 1), (23, 0), (7, 59)])
def test_no_reminder_is_queued_outside_the_allowed_hours(app, db, log_signer, people, hour, minute):
    p = open_vote(db, log_signer, people["anna"])
    when = closing_day(p, hour, minute)
    assert governance.queue_reminders(app.state.sessionmaker, when, TZ) == 0


def test_a_queued_reminder_waits_for_the_allowed_hours(app, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    governance.queue_reminders(app.state.sessionmaker, closing_day(p, 21, 59), TZ)
    assert reminders_at(db, closing_day(p, 22, 30)) == []
    assert len(reminders_at(db, closing_day(p, 21, 59))) == 1


def test_no_reminder_from_before_the_vote_opened():
    rules = Voting.model_validate(VOTING)
    closes = datetime(2026, 11, 19, 22, 59, tzinfo=UTC)
    opened = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)  # 13:00 local, after the 09:00 slot
    now = datetime(2026, 11, 19, 12, 30, tzinfo=UTC)
    assert governance.due_reminder(rules, opened, closes, now, TZ) is None


def test_reminders_can_be_switched_off(app, db, log_signer, people):
    db.get(ConfigKV, "voting").value_json = {**VOTING, "reminder_times": []}
    db.commit()
    p = open_vote(db, log_signer, people["anna"])
    assert governance.queue_reminders(app.state.sessionmaker, closing_day(p, 18), TZ) == 0


@pytest.mark.parametrize(
    "bad",
    [
        {"reminder_times": ["07:00"]},
        {"reminder_times": ["23:00"]},
        {"reminder_window": ["22:00", "08:00"]},
    ],
)
def test_reminder_settings_are_checked(bad):
    with pytest.raises(ValidationError):
        Voting.model_validate({**VOTING, **bad})


def test_notification_is_rolled_back_with_the_change(db, log_signer, people):
    governance.open_proposal(
        db, people["anna"], "Never mind?", ("Yes", "No"), days=3,
        signer=log_signer, channel="web",
    )  # fmt: skip
    db.rollback()
    assert db.scalar(select(func.count()).select_from(Notification)) == 0


# --- COMMONS writes the message ----------------------------------------------


def test_the_agent_writes_the_message_from_the_facts(client, db, fake_model, log_signer, people):
    open_vote(db, log_signer, people["anna"])
    (ben,) = [
        i
        for i in client.get("/internal/notifications", headers=AUTH).json()["items"]
        if i["recipients"] == [BEN]
    ]
    assert ben["text"] is None  # not written yet
    fake_model.take(says("Let me check… yes, it is."))
    r = client.post(
        "/internal/assistant",
        json={"sender": BEN, "room_id": "!dm", "text": "Is the pump still broken?", "direct": True},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    fake_model.take(says("Hi Ben! There's a new vote on buying a pump. Tap 1️⃣ or 2️⃣."))
    r = client.post(f"/internal/notifications/{ben['id']}/text", json={}, headers=AUTH)
    assert r.json() == {
        "text": "Hi Ben! There's a new vote on buying a pump. Tap 1️⃣ or 2️⃣.",
        "done": False,
    }
    *_, asked, answered, prompt = (m.content for m in fake_model.seen[-1])
    assert asked.endswith("Is the pump still broken?")  # after the chat so far
    assert answered == "Let me check… yes, it is."
    assert "Buy a new pump?" in prompt
    assert "1\ufe0f\u20e3 Yes" in prompt
    assert prompt.endswith("Write your message to Ben in your own words, sticking to these facts.")
    assert "Buy a new pump?" not in fake_model.seen[-1][0].content  # never the system turn
    assert set(fake_model.tools[-1]) <= {"look_up", "community_guide", "weather"}  # no acting
    # Written once: asked again, it says the same, without the model.
    again = client.post(f"/internal/notifications/{ben['id']}/text", json={}, headers=AUTH)
    assert again.json()["text"] == r.json()["text"]
    assert len(fake_model.seen) == 2


def test_without_the_model_the_message_waits(client, db, fake_model, log_signer, people):
    open_vote(db, log_signer, people["anna"])
    first = client.get("/internal/notifications", headers=AUTH).json()["items"][0]
    r = client.post(f"/internal/notifications/{first['id']}/text", json={}, headers=AUTH)
    assert r.json() == {"text": None, "done": False}  # no canned text instead
    assert first["id"] in [
        i["id"] for i in client.get("/internal/notifications", headers=AUTH).json()["items"]
    ]


def test_a_message_about_an_ended_vote_is_not_written(client, db, fake_model, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    first = client.get("/internal/notifications", headers=AUTH).json()["items"][0]
    board_member(db, log_signer, people["cara"])
    cancel(db, log_signer, people["cara"], p, "Duplicate")
    r = client.post(f"/internal/notifications/{first['id']}/text", json={}, headers=AUTH)
    assert r.json() == {"text": None, "done": True}
    assert fake_model.seen == []


def test_a_secret_vote_asks_for_the_answer_in_words(client, db, log_signer, people):
    open_vote(db, log_signer, people["anna"], secret=True)
    (item,) = outbox(client)
    assert "secret vote" in item["facts"]
    assert en.VOTE_CHAT_WRITE in item["facts"]


# --- delivery (bot/notify.py) --------------------------------------------------


class FakeRooms:
    def __init__(self, rooms=None):
        self.rooms = rooms or {}
        self.sent: list[tuple[str, str]] = []
        self.created: list[str] = []
        self.fail_for: set[str] = set()

    async def joined_rooms(self):
        return list(self.rooms)

    async def members(self, room_id):
        return self.rooms[room_id]

    async def create_direct(self, user_id):
        self.created.append(user_id)
        room = f"!new{len(self.created)}:{SERVER}"
        self.rooms[room] = {BOT: "join", user_id: "invite"}
        return room

    async def can_encrypt_for(self, room_id, user_id):
        return True

    async def send(self, room_id, text, html=None):
        if room_id in self.fail_for:
            raise RuntimeError("no")
        self.sent.append((room_id, text))
        return "$sent"

    async def react(self, room_id, event_id, key):
        pass


class FakeApp:
    def __init__(self, items, written=None):
        self.items = items
        self.done: list[int] = []
        self.written = written or {}  # id -> (text, nothing left to say)
        self.asked: list[int] = []

    async def notification_text(self, notification_id):
        self.asked.append(notification_id)
        return self.written.get(notification_id, (None, False))

    async def notifications(self):
        return [i for i in self.items if i["id"] not in self.done]

    async def delivered(self, notification_id):
        self.done.append(notification_id)


def item(*recipients):
    return {"id": 1, "text": "hello", "recipients": list(recipients)}


def test_sends_to_the_existing_direct_chat():
    rooms = FakeRooms({
        "!dm": {BOT: "join", BEN: "join"},
        "!group": {BOT: "join", BEN: "join", CARA: "join"},
        "!left": {BOT: "join", CARA: "leave"},
    })  # fmt: skip
    app = FakeApp([item(BEN, BOT, "@stranger:other.example")])
    anyio.run(Notifier(rooms, app, BOT).tick)
    assert rooms.sent == [("!dm", "hello")]
    assert rooms.created == []
    assert app.done == [1]


def test_asks_commons_to_write_it():
    rooms = FakeRooms({"!dm": {BOT: "join", BEN: "join"}})
    app = FakeApp([{"id": 1, "text": None, "recipients": [BEN]}], {1: ("Hi Ben!", False)})
    anyio.run(Notifier(rooms, app, BOT).tick)
    assert app.asked == [1]
    assert rooms.sent == [("!dm", "Hi Ben!")]
    assert app.done == [1]


def test_waits_while_commons_cannot_write_it():
    rooms = FakeRooms({"!dm": {BOT: "join", BEN: "join"}})
    app = FakeApp([{"id": 1, "text": None, "recipients": [BEN]}])
    anyio.run(Notifier(rooms, app, BOT).tick)
    assert rooms.sent == []
    assert app.done == []


def test_nothing_left_to_say_is_not_sent():
    rooms = FakeRooms({"!dm": {BOT: "join", BEN: "join"}})
    app = FakeApp([{"id": 1, "text": None, "recipients": [BEN]}], {1: (None, True)})
    anyio.run(Notifier(rooms, app, BOT).tick)
    assert rooms.sent == []
    assert app.done == [1]


def test_never_in_the_community_room_even_with_two_members():
    rooms = FakeRooms({"!village": {BOT: "join", BEN: "join"}})
    app = FakeApp([item(BEN)])
    anyio.run(Notifier(rooms, app, BOT, community_room=lambda: "!village").tick)
    assert rooms.created == [BEN]
    assert all(room != "!village" for room, _ in rooms.sent)


def test_invites_once_and_sends_after_the_member_joined():
    rooms = FakeRooms()
    app = FakeApp([item(BEN)])
    notifier = Notifier(rooms, app, BOT)
    anyio.run(notifier.tick)
    anyio.run(notifier.tick)
    assert rooms.created == [BEN]
    assert rooms.sent == []
    assert app.done == []
    rooms.rooms[f"!new1:{SERVER}"][BEN] = "join"
    anyio.run(notifier.tick)
    assert rooms.sent == [(f"!new1:{SERVER}", "hello")]
    assert app.done == [1]


def test_one_failure_does_not_block_or_repeat_the_others():
    rooms = FakeRooms({"!b": {BOT: "join", BEN: "join"}, "!c": {BOT: "join", CARA: "join"}})
    rooms.fail_for = {"!b"}
    app = FakeApp([item(BEN, CARA)])
    notifier = Notifier(rooms, app, BOT)
    anyio.run(notifier.tick)
    assert rooms.sent == [("!c", "hello")]
    assert app.done == []
    rooms.fail_for = set()
    anyio.run(notifier.tick)
    assert sorted(rooms.sent) == [("!b", "hello"), ("!c", "hello")]
    assert app.done == [1]


def test_gives_up_after_many_tries():
    rooms = FakeRooms({"!b": {BOT: "join", BEN: "invite"}})
    app = FakeApp([item(BEN)])
    notifier = Notifier(rooms, app, BOT)
    for _ in range(MAX_TRIES):
        anyio.run(notifier.tick)
    assert rooms.sent == []
    assert app.done == [1]
