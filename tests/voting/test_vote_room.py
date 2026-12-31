"""Votes in the COMMONS room and taps in direct chats.

The room gets the announcement and the result (as a reply); ballots are taken
only by tapping on the vote message in a member's own direct chat.
"""

from __future__ import annotations

import anyio
import pytest
from sqlalchemy import func, select
from tests.conftest import INTERNAL_TOKEN, SERVER, VOTING, calls, says, votes_cast

from app.base import community_room, members
from app.base.assistant import SlidingWindowLimit
from app.base.models import ConfigKV, DecisionLog, utcnow
from app.notifications import feed as room_feed
from app.notifications.models import Notification
from app.voting import governance
from bot.feed import RoomFeed
from bot.notify import Notifier

AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
ANNA, BEN, CARA = (f"@{n}:{SERVER}" for n in ("anna", "ben", "cara"))
BOT = f"@commons:{SERVER}"
ONE, TWO, SHRUG = "1️⃣", "2️⃣", "\U0001f937"


@pytest.fixture
def people(db, log_signer):
    db.add(ConfigKV(key="voting", value_json=VOTING))
    found = {
        n: members.add_member(db, f"@{n}:{SERVER}", n.title(), (), signer=log_signer)
        for n in ("anna", "ben", "cara")
    }
    db.commit()
    return found


def open_vote(db, signer, member, **kw):
    p = governance.open_proposal(
        db, member, "Buy a new pump?", ("Yes", "No"), days=3,
        signer=signer, channel="web", **kw,
    )  # fmt: skip
    db.commit()
    return p


def feed(db, kind):
    """The room's lines of `kind` as the bot gets them."""
    db.expire_all()
    rows = db.scalars(
        select(Notification).where(Notification.kind == kind, Notification.user_id.is_(None))
    )
    lines = room_feed.lines(db)
    return [{**room_feed.item(db, n, lines[n.kind]), "facts": n.details["facts"]} for n in rows]


def written_for(client, item) -> str:
    """What COMMONS' (fake) agent was told when it wrote this private message."""
    model = client.app.state.assistant._model
    model.take(says("ok"))
    r = client.post(f"/internal/notifications/{item['id']}/text", json={}, headers=AUTH)
    assert r.json()["text"] == "ok"
    return model.seen[-1][-1].content


def remember(client, pid, kind="room", event="$room", room=None, user=None):
    room = room or ("!dm:x" if kind == "direct" else "!room:x")
    body = {"proposal_id": pid, "kind": kind, "room_id": room, "event_id": event}
    if user:
        body["user_id"] = user
    return client.post("/internal/vote-messages", json=body, headers=AUTH)


def tap(client, sender, event, key, room="!dm:x"):
    body = {"sender": sender, "room_id": room, "event_id": event, "key": key}
    r = client.post("/internal/taps", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["reply"]


def ballots(db, member=None):
    return votes_cast(db, member)


# --- the room announcement ----------------------------------------------------------


def test_opening_announces_the_vote_in_the_room(db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    (row,) = feed(db, "proposal.opened")
    text = row["facts"]
    assert f"New vote #{p.id}" in text
    assert "Buy a new pump?" in text
    assert "Options: Yes · No" in text
    assert ONE not in text  # nothing to react to: ballots aren't taken in the room
    assert "Votes aren't taken here" in text
    assert "The decision will be posted here" in text
    assert "Closes " in text
    assert "open vote" in text
    assert row["proposal_id"] == p.id


def test_the_room_says_when_a_vote_is_secret(db, log_signer, people):
    open_vote(db, log_signer, people["anna"], secret=True)
    (row,) = feed(db, "proposal.opened")
    assert "secret vote" in row["facts"]


def test_the_announcement_is_remembered(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    assert remember(client, p.id).status_code == 200
    assert remember(client, p.id).status_code == 200  # a replay changes nothing
    db.expire_all()
    (m,) = db.scalars(select(Notification).where(Notification.chat_message_id.is_not(None)))
    assert (m.kind, m.user_id) == ("proposal.opened", None)
    assert (m.details["room_id"], m.chat_message_id) == ("!room:x", "$room")


def test_each_members_message_is_remembered_for_them(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    assert remember(client, p.id, kind="direct", event="$ben", user=BEN).status_code == 200
    assert remember(client, p.id, kind="direct", event="$ben", user=BEN).status_code == 200
    db.expire_all()
    (m,) = db.scalars(select(Notification).where(Notification.chat_message_id == "$ben"))
    assert (m.kind, m.user_id, m.details["room_id"]) == ("vote.opened", people["ben"].id, "!dm:x")


@pytest.mark.parametrize(
    ("kind", "user", "status"),
    [("direct", None, 400), ("room", BEN, 400), ("direct", "@nobody:" + SERVER, 404)],
)
def test_vote_messages_are_checked(client, db, log_signer, people, kind, user, status):
    p = open_vote(db, log_signer, people["anna"])
    assert remember(client, p.id, kind=kind, user=user).status_code == status


def test_unknown_vote_is_refused(client, db, people):
    assert remember(client, 999).status_code == 404


def test_the_result_replies_to_the_announcement(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    remember(client, p.id)
    for who in ("anna", "ben", "cara"):
        governance.cast_vote(db, people[who], p.id, p.options[0].id, signer=log_signer,
                             channel="web")  # fmt: skip
        db.commit()
    (row,) = feed(db, "proposal.closed")
    assert (row["reply_room"], row["reply_to"]) == ("!room:x", "$room")
    assert "Decided: Yes · 100 %" in row["facts"]
    assert "Yes: 3" in row["facts"]


def test_a_cancelled_vote_is_announced_with_its_reason(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    remember(client, p.id)
    members.grant_role(db, people["cara"], "board", None, signer=log_signer, channel="web")
    governance.cancel_proposal(db, people["cara"], p.id, "Duplicate", signer=log_signer,
                               channel="web")  # fmt: skip
    db.commit()
    (row,) = feed(db, "proposal.cancelled")
    assert row["reply_to"] == "$room"
    assert f"Vote #{p.id} cancelled" in row["facts"]
    assert "Reason: Duplicate" in row["facts"]


# --- taps in direct chats -----------------------------------------------------------


def test_direct_messages_carry_the_buttons(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    items = client.get("/internal/notifications", headers=AUTH).json()["items"]
    (item,) = [i for i in items if i["recipients"] == [BEN]]
    assert item["proposal_id"] == p.id
    assert item["keys"] == [ONE, TWO, SHRUG]
    told = written_for(client, item)
    assert f"tap {ONE} to {TWO} below" in told
    assert "or just tell me" in told
    assert f"{ONE} Yes" in told


def test_a_tap_in_your_own_direct_chat_is_your_ballot(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    remember(client, p.id, kind="direct", event="$ben", user=BEN)
    assert "Recorded your vote: Yes on “Buy a new pump?”. You can change it until" in tap(
        client, BEN, "$ben", ONE
    )
    assert "No" in tap(client, BEN, "$ben", "2⃣")  # without the variation selector
    assert "Abstain" in tap(client, BEN, "$ben", SHRUG)
    (ballot,) = ballots(db)
    assert (ballot.user_id, ballot.option_id) == (people["ben"].id, None)


@pytest.mark.parametrize(
    ("sender", "event", "key"),
    [
        (CARA, "$ben", ONE),  # someone else's direct message
        (BEN, "$room", ONE),  # the room announcement: public, never a ballot
        (BEN, "$ben", "👍"),  # not an option
        (BEN, "$ben", "6️⃣"),  # this vote has two options
        (BEN, "$unknown", ONE),
    ],
)
def test_other_taps_are_not_ballots(client, db, log_signer, people, sender, event, key):
    p = open_vote(db, log_signer, people["anna"])
    remember(client, p.id)
    remember(client, p.id, kind="direct", event="$ben", user=BEN)
    assert tap(client, sender, event, key) is None
    assert ballots(db) == []


def test_no_tap_after_the_vote_ended(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    remember(client, p.id, kind="direct", event="$ben", user=BEN)
    members.grant_role(db, people["cara"], "board", None, signer=log_signer, channel="web")
    governance.cancel_proposal(db, people["cara"], p.id, "Off", signer=log_signer, channel="web")
    db.commit()
    assert "couldn't record" in tap(client, BEN, "$ben", ONE)
    assert ballots(db) == []


def test_non_members_and_deactivated_members_get_a_polite_refusal(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    remember(client, p.id, kind="direct", event="$ben", user=BEN)
    refused = "Only active COMMONS members can answer"
    assert refused in tap(client, "@eve:other.example", "$ben", ONE)
    people["ben"].deactivated_at = utcnow()
    db.commit()
    assert refused in tap(client, BEN, "$ben", ONE)
    assert ballots(db) == []


def test_taps_after_the_close_are_refused(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    remember(client, p.id, kind="direct", event="$ben", user=BEN)
    governance.close_if_due(db, p.id, signer=log_signer, now=p.closes_at)
    db.commit()
    assert "votes are no longer taken" in tap(client, BEN, "$ben", ONE)
    assert ballots(db) == []


def test_a_changed_tap_replaces_the_vote(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    remember(client, p.id, kind="direct", event="$ben", user=BEN)
    tap(client, BEN, "$ben", ONE)
    tap(client, BEN, "$ben", TWO)
    assert [r.option_id for r in ballots(db)] == [p.options[1].id]
    kinds = db.scalars(
        select(DecisionLog.kind).where(DecisionLog.kind.in_(("vote.cast", "vote.changed")))
    ).all()
    assert kinds == ["vote.cast", "vote.changed"]
    entry = db.scalar(select(DecisionLog).where(DecisionLog.kind == "vote.changed"))
    assert (entry.payload_json["channel"], entry.payload_json["option_id"]) == (
        "matrix",
        p.options[1].id,
    )


def test_taps_never_count_in_a_secret_vote(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"], secret=True)
    remember(client, p.id, kind="direct", event="$ben", user=BEN)
    assert tap(client, BEN, "$ben", ONE) is None
    assert ballots(db) == []


def test_taps_are_rate_limited_per_sender(app, client, db, log_signer, people):
    app.state.tap_limit = SlidingWindowLimit(2)
    p = open_vote(db, log_signer, people["anna"])
    remember(client, p.id, kind="direct", event="$ben", user=BEN)
    tap(client, BEN, "$ben", ONE)
    tap(client, BEN, "$ben", TWO)
    assert "a lot of taps" in tap(client, BEN, "$ben", ONE)


# --- replies to the vote message in a direct chat ---------------------------------


def reply(client, text, quoted="", sender=BEN, direct=True, room="!dm:x"):
    body = {"sender": sender, "room_id": room, "text": text, "direct": direct, "quoted": quoted}
    r = client.post("/internal/assistant", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["reply"]


def test_a_reply_to_the_vote_message_is_read_with_the_message(
    client, db, fake_model, log_signer, people
):
    p = open_vote(db, log_signer, people["anna"])
    message = f"New vote #{p.id}\nBuy a new pump?\n1️⃣ Yes\n2️⃣ No"
    fake_model.take(calls("vote", vote_number=p.id, choice="2"))
    assert reply(client, "2", quoted=message).startswith("Recorded your vote: No")
    assert message in fake_model.seen[0][-1].content
    (ballot,) = ballots(db)
    assert ballot.option_id == p.options[1].id


def test_an_ended_vote_takes_no_ballot(client, db, fake_model, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    governance.close_if_due(db, p.id, signer=log_signer, now=p.closes_at)
    db.commit()
    fake_model.take(calls("vote", vote_number=p.id, choice="1"))
    assert reply(client, "1") == f"There is no open vote #{p.id}, so nothing was recorded."
    assert ballots(db) == []


# --- the COMMONS room is never a private chat -------------------------------------


@pytest.fixture
def community(db):
    db.add(ConfigKV(key=community_room.ROOM_KEY, value_json="!room:x"))
    db.commit()


def test_no_private_vote_message_in_the_community_room(client, db, log_signer, people, community):
    p = open_vote(db, log_signer, people["anna"])
    r = remember(client, p.id, kind="direct", event="$ben", user=BEN, room="!room:x")
    assert r.status_code == 400


def test_no_ballot_from_the_community_room_however_few_are_in_it(
    client, db, fake_model, log_signer, people, community
):
    p = open_vote(db, log_signer, people["anna"])
    remember(client, p.id, kind="direct", event="$ben", user=BEN)
    assert tap(client, BEN, "$ben", ONE, room="!room:x") is None
    fake_model.take(calls("vote", vote_number=p.id, choice="1"), says("Done."))
    reply(client, "1", room="!room:x")
    assert "vote" not in fake_model.tools[-1]  # the room is shared: no vote tool
    assert ballots(db) == []


def test_a_tap_counts_only_in_the_room_the_message_was_sent_to(client, db, log_signer, people):
    p = open_vote(db, log_signer, people["anna"])
    remember(client, p.id, kind="direct", event="$ben", user=BEN)
    assert tap(client, BEN, "$ben", ONE, room="!elsewhere:x") is None
    assert ballots(db) == []


def test_the_bot_never_uses_the_community_room_as_a_private_chat():
    rooms = FakeRooms()
    rooms.rooms = {"!room:x": {BOT: "join", BEN: "join"}}
    created = []

    async def create_direct(user_id):
        created.append(user_id)
        rooms.rooms["!new:x"] = {BOT: "join", user_id: "invite"}
        return "!new:x"

    rooms.create_direct = create_direct
    app = FakeApp([{"id": 1, "text": "t", "recipients": [BEN], "proposal_id": 7, "keys": []}])
    anyio.run(Notifier(rooms, app, BOT, community_room=lambda: "!room:x").tick)
    assert rooms.sent == []
    assert created == [BEN]


# --- welcome -------------------------------------------------------------------------


def test_a_new_member_is_welcomed_once_in_a_private_chat(client, db, people, community):
    newbie = members.ensure_member(db, f"@dora:{SERVER}", SERVER)
    db.commit()
    members.ensure_member(db, f"@dora:{SERVER}", SERVER)  # already there: no second welcome
    db.commit()
    items = client.get("/internal/notifications", headers=AUTH).json()["items"]
    (item,) = [i for i in items if i["recipients"] == [newbie.matrix_user_id]]
    told = written_for(client, item)
    assert "dora has just become a member" in told
    assert "Votes come to them here" in told
    assert item["invite_to"] == "!room:x"
    assert item["max_tries"] > 1000
    assert item["keys"] == []


def test_members_added_by_admins_are_not_welcomed_twice(db, people):
    members.queue_welcome(db, people["ben"])
    members.queue_welcome(db, people["ben"])
    db.commit()
    count = db.scalar(select(func.count()).where(Notification.kind == "welcome"))
    assert count == 1


def test_the_bot_invites_to_the_community_room_and_waits_longer():
    rooms = FakeRooms()
    invited = []

    async def invite(room_id, user_id):
        invited.append((room_id, user_id))

    rooms.invite = invite
    rooms.rooms["!dm"][BEN] = "invite"  # not accepted yet
    item = {"id": 1, "text": "hi", "recipients": [BEN], "keys": [], "invite_to": "!room:x",
            "max_tries": 500}  # fmt: skip
    app = FakeApp([item])
    notifier = Notifier(rooms, app, BOT)
    for _ in range(300):
        anyio.run(notifier.tick)
    assert invited == [("!room:x", BEN)]  # once
    assert app.done == []  # still waiting for the private chat to be accepted


# --- the bot: room feed ---------------------------------------------------------------


class FakeRoom:
    def __init__(self):
        self.posts: list[tuple] = []

    async def send_notice(self, room_id, text):
        self.posts.append(("notice", room_id, text))
        return "$n"

    async def send_alert(self, room_id, text):
        self.posts.append(("alert", room_id, text))
        return "$a"

    async def edit_notice(self, room_id, event_id, text):
        pass

    async def set_topic(self, room_id, text):
        return True

    async def send_announcement(self, room_id, text, html):
        self.posts.append(("announce", room_id, text, html))
        return "$ann"

    async def send_reply(self, room_id, reply_to, text, html):
        self.posts.append(("reply", room_id, reply_to, text))
        return "$rep"


def run_feed(items, room_id="!room:x"):
    room = FakeRoom()
    told: list[tuple] = []

    async def announced(pid, room, event):
        told.append((pid, room, event))

    async def go():
        f = RoomFeed(room, on_announced=announced)
        if room_id:
            await f.set_room(room_id)
        for item in items:
            await f.on_feed(item)
        await f.close()

    anyio.run(go)
    return room.posts, told


def test_bot_announces_and_reports_the_event():
    item = {"id": 1, "kind": "proposal.opened", "text": "@room vote", "html": "<p>v</p>"}
    posts, told = run_feed([{**item, "proposal_id": 7}])
    assert posts == [("announce", "!room:x", "@room vote", "<p>v</p>")]
    assert told == [(7, "!room:x", "$ann")]


def test_bot_replies_with_the_result_in_the_same_room():
    item = {"id": 2, "kind": "proposal.closed", "text": "passed", "reply_room": "!room:x",
            "reply_to": "$ann"}  # fmt: skip
    posts, _ = run_feed([item])
    assert posts == [("reply", "!room:x", "$ann", "passed")]
    posts, _ = run_feed([{**item, "reply_room": "!old:x"}])  # room changed since
    assert posts == [("reply", "!room:x", None, "passed")]


def test_bot_posts_nothing_without_a_community_room():
    posts, told = run_feed([{"id": 1, "kind": "proposal.opened", "text": "v", "proposal_id": 7}],
                           room_id=None)  # fmt: skip
    assert posts == []
    assert told == []


# --- the bot: direct messages with buttons ------------------------------------------


class FakeRooms:
    def __init__(self):
        self.rooms = {"!dm": {BOT: "join", BEN: "join"}}
        self.sent, self.reactions = [], []

    async def joined_rooms(self):
        return list(self.rooms)

    async def members(self, room_id):
        return self.rooms[room_id]

    async def create_direct(self, user_id):
        raise AssertionError

    async def can_encrypt_for(self, room_id, user_id):
        return True

    async def send(self, room_id, text, html=None):
        self.sent.append(room_id)
        return "$msg"

    async def react(self, room_id, event_id, key):
        self.reactions.append((room_id, event_id, key))


class FakeApp:
    def __init__(self, items):
        self.items, self.done, self.mapped = items, [], []

    async def notifications(self):
        return [i for i in self.items if i["id"] not in self.done]

    async def delivered(self, nid):
        self.done.append(nid)

    async def vote_message(self, pid, kind, room, event, user):
        self.mapped.append((pid, kind, room, event, user))

    async def shown(self, nid, room, event):
        self.mapped.append((nid, room, event))


def test_bot_adds_buttons_and_reports_the_message():
    rooms = FakeRooms()
    app = FakeApp([{"id": 1, "text": "t", "recipients": [BEN], "proposal_id": 7,
                    "keys": [ONE, TWO, SHRUG]}])  # fmt: skip
    anyio.run(Notifier(rooms, app, BOT).tick)
    assert app.mapped == [(7, "direct", "!dm", "$msg", BEN)]
    assert rooms.reactions == [("!dm", "$msg", k) for k in (ONE, TWO, SHRUG)]
    assert app.done == [1]


def test_an_invitation_gets_its_emojis_and_is_reported_too():
    rooms = FakeRooms()
    app = FakeApp([{"id": 4, "text": "t", "recipients": [BEN], "keys": ["✅", "❌"]}])
    anyio.run(Notifier(rooms, app, BOT).tick)
    assert app.mapped == [(4, "!dm", "$msg")]
    assert rooms.reactions == [("!dm", "$msg", k) for k in ("✅", "❌")]
    assert app.done == [4]


def test_results_get_no_buttons():
    rooms = FakeRooms()
    app = FakeApp([{"id": 1, "text": "t", "recipients": [BEN], "proposal_id": 7, "keys": []}])
    anyio.run(Notifier(rooms, app, BOT).tick)
    assert app.mapped == []
    assert rooms.reactions == []
