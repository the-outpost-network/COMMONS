"""Who hears of a new, changed or cancelled event, what they are told, that a message
that is no longer news is dropped, and answering an invitation with one tap."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import time_machine
from sqlalchemy import select
from tests.conftest import INTERNAL_TOKEN, SERVER

from app.base import community, community_room, members
from app.base.models import ConfigKV, Space
from app.events import events, messages
from app.events.events import EventSpec
from app.notifications.models import Notification

AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
NOW = datetime(2027, 3, 10, 12, tzinfo=UTC)
FRIDAY = datetime(2027, 3, 12, 19, tzinfo=UTC)


@pytest.fixture
def people(db, log_signer):
    made = {
        n: members.add_member(db, f"@{n}:{SERVER}", n.title(), roles, signer=log_signer)
        for n, roles in (("nora", ()), ("tom", ()), ("mia", ()), ("sam", ()), ("bea", ("board",)))
    }
    for name in ("Theatre", "Sauna"):
        db.add(Space(property_id=community.main_property(db).id, slug=name.lower(), name=name))
    db.commit()
    return made


@pytest.fixture
def spaces(db, people):
    return {s.name: s.id for s in events.open_spaces(db)}


@pytest.fixture
def film(db, people, spaces):
    """Nora hosts; Tom said yes, Mia maybe, Bea no, and Sam nothing."""
    event = events.create(
        db, people["nora"], EventSpec("Film night", FRIDAY, space_id=spaces["Theatre"]), now=NOW
    )
    for who, said in (("tom", "yes"), ("mia", "maybe"), ("bea", "no")):
        events.answer(db, people[who], event, said, now=NOW)
    db.commit()
    return event


def _private(db) -> list[Notification]:
    q = select(Notification).where(
        Notification.subject_kind == "event", Notification.user_id.is_not(None)
    )
    return list(db.scalars(q.order_by(Notification.id)))


def invited(db, people) -> list[str]:
    names = {p.id: n for n, p in people.items()}
    return sorted(names[n.user_id] for n in _private(db) if n.kind == events.INVITED)


def in_room(db) -> list[Notification]:
    q = select(Notification).where(
        Notification.subject_kind == "event", Notification.user_id.is_(None)
    )
    return list(db.scalars(q))


def told(db, people) -> dict[str, set[str]]:
    names = {p.id: n for n, p in people.items()}
    out: dict[str, set[str]] = {}
    for n in _private(db):
        if n.kind == events.INVITED:
            continue
        out.setdefault(n.kind, set()).add(names[n.user_id])
    return out


def facts(db, who, now=NOW) -> str | None:
    n = db.scalars(
        select(Notification)
        .where(Notification.user_id == who.id, Notification.subject_kind == "event")
        .order_by(Notification.id.desc())
    ).first()
    return messages.MESSAGES[n.kind](db, n, now, community.timezone(db)).get("facts")


def test_answering_tells_nobody(db, people, film):
    assert told(db, people) == {}


# --- the invitation --------------------------------------------------------------------


def test_everyone_but_the_host_is_invited_once(db, people, film, spaces):
    assert invited(db, people) == ["bea", "mia", "sam", "tom"]
    later = EventSpec("Film night", FRIDAY + timedelta(hours=1), space_id=spaces["Theatre"])
    events.change(db, people["nora"], film, later, now=NOW)
    db.commit()
    assert invited(db, people) == ["bea", "mia", "sam", "tom"]


def test_the_invitation_says_what_when_where_and_how_to_answer(db, people, film):
    said = facts(db, people["sam"])
    assert "Nora is hosting a new event: “Film night”, Fri 12 Mar 2027, 19:00, Theatre." in said
    assert "Ask if they are coming" in said
    assert "They can bring guests" in said


def test_only_those_it_is_for_are_invited_and_the_room_hears_nothing(db, people, spaces):
    def for_only(*names: str) -> EventSpec:
        ids = frozenset(people[n].id for n in names)
        return EventSpec("Budget", FRIDAY, space_id=spaces["Theatre"], user_ids=ids)

    event = events.create(db, people["nora"], for_only("tom"), now=NOW)
    db.commit()
    assert invited(db, people) == ["tom"]
    assert in_room(db) == []
    # Mia is added later: she is invited then, and Tom isn't a second time.
    events.change(db, people["nora"], event, for_only("tom", "mia"), now=NOW)
    db.commit()
    assert invited(db, people) == ["mia", "tom"]


def test_an_invitation_is_no_news_once_answered_started_or_cancelled(db, people, film):
    def waits(who: str, now=NOW) -> bool:
        n = next(
            n for n in _private(db) if n.user_id == people[who].id and n.kind == events.INVITED
        )
        return bool(messages.invited(db, n, now, community.timezone(db)))

    assert waits("sam")
    assert not waits("tom")  # said yes on the web before it went out
    assert not waits("sam", FRIDAY)
    events.cancel(db, people["nora"], film, "x", now=NOW)
    db.commit()
    assert not waits("sam")


# --- the COMMONS room ------------------------------------------------------------------


@pytest.fixture
def clock():
    with time_machine.travel(NOW, tick=False) as moving:
        yield moving


def test_an_event_for_everyone_is_announced_once_in_the_room(clock, db, people, film, spaces):
    (post,) = in_room(db)
    said = post.details["facts"]
    assert "Nora is hosting a new event: “Film night”" in said
    assert "in their private chat with you" in said
    moved = EventSpec("Film night", FRIDAY, space_id=spaces["Sauna"])
    events.change(db, people["nora"], film, moved, now=NOW)
    events.cancel(db, people["nora"], film, "x", now=NOW)
    db.commit()
    assert [n.id for n in in_room(db)] == [post.id]


@pytest.mark.quiet_hours
def test_an_announcement_waiting_for_the_morning_says_what_is_true_then(clock, db, people, spaces):
    clock.move_to(datetime(2027, 3, 10, 23, 30, tzinfo=UTC))
    night = datetime.now(UTC)
    spec = EventSpec("Film night", FRIDAY, space_id=spaces["Theatre"])
    event = events.create(db, people["nora"], spec, now=night)
    db.commit()
    (post,) = in_room(db)
    assert post.send_at > night
    moved = EventSpec("Film night", FRIDAY, space_id=spaces["Sauna"])
    events.change(db, people["nora"], event, moved, now=night)
    db.commit()
    (post,) = in_room(db)
    assert "Sauna" in post.details["facts"]
    events.cancel(db, people["nora"], event, "x", now=night)
    db.commit()
    assert in_room(db) == []


# --- answering with one tap ------------------------------------------------------------

ROOM = f"!dm-sam:{SERVER}"


@pytest.fixture
def sams(clock, client, db, people, film):
    """Sam's invitation, shown in his private chat."""
    r = client.get("/internal/notifications", headers=AUTH)
    (item,) = (i for i in r.json()["items"] if i["recipients"] == [f"@sam:{SERVER}"])
    assert item["keys"] == ["✅", "🤔", "❌"]
    body = {"room_id": ROOM, "event_id": "$sam"}
    r = client.post(f"/internal/notifications/{item['id']}/shown", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return item


def tap(client, key, who="sam", room=ROOM, shown="$sam"):
    body = {"sender": f"@{who}:{SERVER}", "room_id": room, "event_id": shown, "key": key}
    r = client.post("/internal/taps", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["reply"]


def answer_of(db, event, who) -> str | None:
    db.expire_all()
    found = events.answer_of(event, who)
    return found.answer if found else None


@pytest.mark.parametrize(("key", "said"), [("✅", "yes"), ("🤔", "maybe"), ("❌\ufe0f", "no")])
def test_a_tap_is_the_answer(client, db, people, film, sams, key, said):
    reply = tap(client, key)
    assert f"Your answer to “Film night” is {said.title()}." in reply
    assert ("tell me how many" in reply) == (said == "yes")
    assert answer_of(db, film, people["sam"]) == said


def test_another_tap_changes_the_answer(client, db, people, film, sams):
    tap(client, "✅")
    tap(client, "❌")
    assert answer_of(db, film, people["sam"]) == "no"


@pytest.mark.parametrize(
    "other",
    [
        {"key": "👍"},
        {"key": "✅", "who": "tom"},  # Sam's invitation, not Tom's
        {"key": "✅", "room": f"!elsewhere:{SERVER}"},
        {"key": "✅", "shown": "$unknown"},
    ],
)
def test_other_taps_answer_nothing(client, db, people, film, sams, other):
    assert tap(client, **other) is None
    assert answer_of(db, film, people["sam"]) is None
    assert answer_of(db, film, people["tom"]) == "yes"


def test_a_tap_is_refused_in_words_when_it_is_full_or_cancelled(
    client, db, people, film, sams, spaces
):
    two = EventSpec("Film night", FRIDAY, space_id=spaces["Theatre"], max_people=2)
    events.change(db, people["nora"], film, two, now=NOW)
    db.commit()
    assert tap(client, "✅") == "This event is full."
    assert answer_of(db, film, people["sam"]) is None
    events.cancel(db, people["nora"], film, "x", now=NOW)
    db.commit()
    assert tap(client, "✅") == "This event was cancelled."


def test_the_community_room_never_shows_a_private_invitation(client, db, sams):
    db.add(ConfigKV(key=community_room.ROOM_KEY, value_json="!room:x"))
    db.commit()
    body = {"room_id": "!room:x", "event_id": "$x"}
    url = "/internal/notifications/{}/shown"
    assert client.post(url.format(sams["id"]), json=body, headers=AUTH).status_code == 400
    body["room_id"] = ROOM
    assert client.post(url.format(999999), json=body, headers=AUTH).status_code == 404


# --- after a change --------------------------------------------------------------------


def test_a_new_time_and_place_is_told_to_everyone_who_answered(db, people, film, spaces):
    moved = EventSpec("Film night", FRIDAY + timedelta(days=1), space_id=spaces["Sauna"])
    events.change(db, people["nora"], film, moved, now=NOW)
    db.commit()
    assert told(db, people) == {events.CHANGED: {"tom", "mia", "bea"}}
    said = facts(db, people["tom"])
    assert "Nora changed the event “Film night”" in said
    assert "It was Fri 12 Mar 2027, 19:00 and is now Sat 13 Mar 2027, 19:00." in said
    assert "The place was Theatre and is now Sauna." in said
    assert "Their answer is still Yes" in said


def test_another_agenda_is_told_to_the_host_only_when_someone_else_wrote_it(
    db, people, film, spaces
):
    def agenda(text: str) -> EventSpec:
        return EventSpec("Film night", FRIDAY, space_id=spaces["Theatre"], agenda=text)

    events.change(db, people["nora"], film, agenda("Popcorn"), now=NOW)
    db.commit()
    assert told(db, people) == {}
    events.change(db, people["bea"], film, agenda("No popcorn"), now=NOW)
    db.commit()
    assert told(db, people) == {events.CHANGED: {"nora"}}
    assert "The time is the same" in facts(db, people["nora"])


def test_cancelled_is_told_to_yes_and_maybe_and_the_host_with_the_reason(db, people, film):
    events.cancel(db, people["bea"], film, "The projector broke", now=NOW)
    db.commit()
    assert told(db, people) == {events.CANCELLED: {"nora", "tom", "mia"}}
    said = facts(db, people["mia"])
    assert "Bea cancelled" in said
    assert "The reason: The projector broke" in said


def test_a_change_is_no_news_once_it_is_cancelled_or_over(db, people, film, spaces):
    moved = EventSpec("Film night", FRIDAY, space_id=spaces["Sauna"])
    events.change(db, people["nora"], film, moved, now=NOW)
    db.commit()
    assert facts(db, people["bea"], FRIDAY + timedelta(days=1)) is None
    events.cancel(db, people["nora"], film, "x", now=NOW)
    db.commit()
    assert facts(db, people["bea"]) is None  # Bea said no: only the change was for her


def test_the_messages_go_out_as_any_other(db, people, film):
    from app.notifications import outbox

    assert set(messages.MESSAGES) <= set(outbox.builders(db))
