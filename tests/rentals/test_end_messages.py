"""The message at the end of a rental: when, to whom, once, and through the outbox."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import anyio
import pytest
from sqlalchemy import select
from tests.conftest import INTERNAL_TOKEN, SERVER

from app.base import members
from app.base.models import ConfigKV, utcnow
from app.notifications.models import ChatNotification
from app.rentals import end_messages, rentables
from app.rentals import rentals as cal
from bot.dm import DirectMessages

T = datetime(2026, 11, 10, 9, 0, tzinfo=UTC)  # the tests seed no time zone: UTC
H = timedelta(hours=1)
MIN = timedelta(minutes=1)
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}


@pytest.fixture
def things(db):
    for name, type_ in (("Ladder", "tool"), ("Van", "vehicle"), ("Saw", "tool")):
        rentables.create(db, rentables.ThingSpec(name=name, type=type_))
    db.commit()
    return {t.slug: t for t in rentables.list_active(db)}


@pytest.fixture
def ana(db):
    m = members.add_member(db, f"@ana:{SERVER}", "Ana")
    db.commit()
    return m


def take(db, member, thing, hours: float | None = 1, start=T):
    ends_at = None if hours is None else start + hours * H
    b = cal.rent(db, member, thing, start, ends_at, channel="matrix", now=start)
    db.commit()
    return b


def queued(db) -> list[ChatNotification]:
    db.expire_all()
    q = select(ChatNotification).where(ChatNotification.kind == end_messages.KIND)
    return list(db.scalars(q.order_by(ChatNotification.id)))


# --- when ----------------------------------------------------------------------


def test_at_the_end_of_a_rental_with_an_end_once(db, things, ana):
    b = take(db, ana, things["saw"])  # until 10:00
    assert end_messages.queue_due(db, T + H - MIN) == 0
    assert end_messages.queue_due(db, T + H) == 1
    assert end_messages.queue_due(db, T + H + MIN) == 0  # once per rental
    assert [n.rental_id for n in queued(db)] == [b.id]


def test_a_rental_without_an_end_ends_after_the_rental_length(db, things, ana):
    b = take(db, ana, things["van"], None)
    assert b.ends_at == T + 2 * H
    assert end_messages.queue_due(db, T + 2 * H - MIN) == 0
    assert end_messages.queue_due(db, T + 2 * H) == 1


def test_the_rental_length_is_a_community_setting(db, things, ana):
    db.add(ConfigKV(key=rentables.SETTINGS_KEY, value_json={"open_rental_hours": 4}))
    db.commit()
    b = take(db, ana, things["van"], None)
    assert b.ends_at == T + 4 * H
    assert end_messages.queue_due(db, T + 2 * H) == 0
    assert end_messages.queue_due(db, T + 4 * H) == 1


def test_none_when_given_back_early_or_cancelled(db, things, ana):
    early = take(db, ana, things["saw"])
    cal.return_item(db, ana, early, now=T + 30 * MIN)
    later = take(db, ana, things["van"], 1, start=T + 5 * H)
    cal.cancel(db, ana, later, now=T)
    db.commit()
    assert end_messages.queue_due(db, T + 7 * H) == 0


def test_none_for_a_space_rented_once(db, things, ana):
    hall = things["ladder"]
    take(db, ana, hall)
    hall.type, hall.archived_at = "space", T
    db.commit()
    assert end_messages.queue_due(db, T + H) == 0


def test_none_for_a_rental_that_ended_long_ago(db, things, ana):
    """Old rentals nobody gave back end without a message out of the blue."""
    take(db, ana, things["saw"])
    assert end_messages.queue_due(db, T + H + end_messages.CATCH_UP) == 0


@pytest.mark.parametrize(
    ("hhmm", "quiet"),
    [("21:59", False), ("22:00", True), ("03:00", True), ("07:59", True), ("08:00", False)],
)
def test_quiet_hours_across_midnight(hhmm, quiet):
    h, m = map(int, hhmm.split(":"))
    now = datetime(2026, 11, 10, h, m, tzinfo=UTC)
    assert end_messages.is_quiet(now, rentables.RentalSettings(), UTC) is quiet


# --- what it says, and to whom ------------------------------------------------------


def test_the_message_goes_to_the_member_alone(db, things, ana):
    take(db, ana, things["van"])
    end_messages.queue_due(db, T + H)
    [item] = end_messages.pending(db, queued(db), now=T + H, tz=UTC).values()
    assert item["text"] == "Your rental of the van has ended."
    assert item["recipients"] == [ana.matrix_user_id]
    assert item["keys"] == []


def test_it_waits_during_quiet_hours(db, things, ana):
    late = T.replace(hour=22)
    take(db, ana, things["saw"], 1, start=late)  # ends at 23:00
    end_messages.queue_due(db, late + H)
    assert end_messages.pending(db, queued(db), now=late + H, tz=UTC) == {}
    morning = T.replace(hour=8) + 24 * H
    assert len(end_messages.pending(db, queued(db), now=morning, tz=UTC)) == 1


def test_not_to_a_deactivated_member(db, things, ana, log_signer):
    take(db, ana, things["saw"])
    end_messages.queue_due(db, T + H)
    ana.deactivated_at = T + H
    db.commit()
    assert end_messages.pending(db, queued(db), now=T + H, tz=UTC) == {}


def test_the_bot_gets_it_from_the_outbox(client, db, things, ana):
    db.add(
        ConfigKV(
            key=rentables.SETTINGS_KEY,
            value_json={"quiet_hours_start": "00:00", "quiet_hours_end": "00:00"},
        )
    )
    db.commit()
    start = utcnow().replace(second=0, microsecond=0) - 3 * H
    take(db, ana, things["saw"], 2, start=start)
    end_messages.queue_due(db)
    r = client.get("/internal/notifications", headers=AUTH)
    assert r.status_code == 200
    [item] = [i for i in r.json()["items"] if i["text"].startswith("Your rental")]
    assert item["text"] == "Your rental of the saw has ended."
    assert item["recipients"] == [ana.matrix_user_id]
    url = f"/internal/notifications/{item['id']}/delivered"
    assert client.post(url, headers=AUTH).status_code == 200
    r = client.get("/internal/notifications", headers=AUTH)
    assert not [i for i in r.json()["items"] if i["id"] == item["id"]]


# --- the bot delivers private messages from the feed ----------------------------------------

BOT = f"@commons:{SERVER}"
NORA = f"@nora:{SERVER}"


class FakeMatrix:
    bot_user_id = BOT

    def __init__(self, rooms: dict[str, set[str]] | None = None, fail: bool = False) -> None:
        self.rooms = rooms or {}
        self.sent: list[tuple[str, str]] = []
        self.created: list[str] = []
        self.fail = fail

    async def joined_rooms(self) -> list[str]:
        return list(self.rooms)

    async def members(self, room_id: str) -> set[str]:
        return self.rooms[room_id]

    async def create_direct(self, user_id: str) -> str:
        room = f"!new{len(self.created)}:{SERVER}"
        self.created.append(user_id)
        self.rooms[room] = {BOT, user_id}
        return room

    async def send_text(self, room_id: str, text: str) -> None:
        if self.fail:
            raise RuntimeError("matrix down")
        self.sent.append((room_id, text))


def item(**kw):
    return {"id": 7, "kind": "backup.failed", "summary": "the backup failed", "to": NORA, **kw}


def run(dm: DirectMessages, it: dict) -> bool:
    return anyio.run(dm.on_feed, it)


def test_sent_to_the_members_own_room_with_the_bot():
    m = FakeMatrix({"!village:x": {BOT, NORA, f"@ana:{SERVER}"}, "!dm:x": {BOT, NORA}})
    assert run(DirectMessages(m, server_name=SERVER), item()) is True
    assert m.sent == [("!dm:x", "the backup failed")]
    assert m.created == []


def test_never_in_the_community_room_even_with_two_members():
    m = FakeMatrix({"!village:x": {BOT, NORA}})
    dm = DirectMessages(m, server_name=SERVER, community_room=lambda: "!village:x")
    run(dm, item())
    assert m.created == [NORA]
    assert m.sent[0][0] != "!village:x"


def test_room_lines_are_left_to_the_room_feed():
    m = FakeMatrix()
    assert run(DirectMessages(m, server_name=SERVER), item(kind="rental.created")) is False
    assert m.sent == []


@pytest.mark.parametrize("to", ["@eve:evil.example", None, 42])
def test_only_to_members_of_this_server(to):
    m = FakeMatrix({"!dm:x": {BOT, NORA}})
    assert run(DirectMessages(m, server_name=SERVER), item(to=to)) is True
    assert m.sent == []


def test_old_replays_are_skipped():
    m = FakeMatrix({"!dm:x": {BOT, NORA}})
    dm = DirectMessages(m, server_name=SERVER, clock=lambda: T.timestamp() + 2 * 86400)
    run(dm, item(at=T.isoformat()))
    assert m.sent == []


def test_a_matrix_error_does_not_stop_the_stream():
    m = FakeMatrix({"!dm:x": {BOT, NORA}}, fail=True)
    assert run(DirectMessages(m, server_name=SERVER), item()) is True


def test_an_old_reminder_replayed_from_the_feed_never_reaches_the_room():
    """The reminder to give a thing back is gone; one still in the feed stays private."""
    m = FakeMatrix({"!village:x": {BOT, NORA}})
    dm = DirectMessages(m, server_name=SERVER, community_room=lambda: "!village:x")
    assert run(dm, item(kind="rental.overdue")) is True
    assert all(room != "!village:x" for room, _ in m.sent)
