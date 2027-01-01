"""Who is reminded of an event and when, who is asked again, each once, and that the host
hears when someone drops out in the last day."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from tests.conftest import SERVER

from app.base import community, members
from app.base.models import ConfigKV, Space
from app.events import chat, events, messages, reminders
from app.events.events import EventSpec
from app.events.settings import SETTINGS_KEY
from app.notifications.models import Notification

H, D = timedelta(hours=1), timedelta(days=1)
NOW = datetime(2027, 3, 1, 12, tzinfo=UTC)
START = datetime(2027, 3, 12, 19, tzinfo=UTC)


@pytest.fixture
def people(db, log_signer):
    made = {
        n: members.add_member(db, f"@{n}:{SERVER}", n.title(), roles, signer=log_signer)
        for n, roles in (("nora", ()), ("tom", ()), ("mia", ()), ("sam", ()), ("bea", ("board",)))
    }
    db.add(Space(property_id=community.main_property(db).id, slug="theatre", name="Theatre"))
    db.commit()
    return made


def spec(db, starts=START, **more) -> EventSpec:
    return EventSpec("Film night", starts, space_id=events.open_spaces(db)[0].id, **more)


def plan(db, people, starts=START, now=NOW, **more):
    """Nora hosts; Tom said yes, Mia maybe, Bea no, and Sam nothing. All invitations sent."""
    event = events.create(db, people["nora"], spec(db, starts, **more), now=now)
    for who, said in (("tom", "yes"), ("mia", "maybe"), ("bea", "no")):
        events.answer(db, people[who], event, said, now=now)
    sent(db, now)
    return event


@pytest.fixture
def film(db, people):
    return plan(db, people)


def sent(db, now) -> None:
    for n in db.scalars(select(Notification).where(Notification.sent_at.is_(None))):
        n.sent_at = now
    db.commit()


def told(db, people, kind) -> list[str]:
    names = {p.id: n for n, p in people.items()}
    rows = db.scalars(select(Notification).where(Notification.kind == kind))
    return sorted(names[n.user_id] for n in rows)


def latest(db, who, kind) -> Notification:
    q = select(Notification).where(Notification.kind == kind, Notification.user_id == who.id)
    return db.scalars(q.order_by(Notification.id.desc())).first()


def made(db, who, kind, now) -> dict:
    n = latest(db, who, kind)
    return messages.MESSAGES[kind](db, n, now, community.timezone(db))


# --- asking again ----------------------------------------------------------------------


def test_who_has_not_answered_is_asked_once_more_two_days_before(db, people, film):
    assert reminders.queue_due(db, START - 2 * D - H) == 0
    assert reminders.queue_due(db, START - 2 * D) == 1
    assert reminders.queue_due(db, START - 2 * D + H) == 0
    sent(db, START - 2 * D + H)
    assert reminders.queue_due(db, START - H * 4) == 0
    assert told(db, people, events.ASKED_AGAIN) == ["sam"]
    asked = made(db, people["sam"], events.ASKED_AGAIN, START - 2 * D)
    assert "haven't answered yet" in asked["facts"]
    assert asked["keys"] == ["✅", "🤔", "❌"]


def test_nobody_is_asked_again_within_a_day_of_the_invitation(db, people):
    invited = START - D - 12 * H
    plan(db, people, now=invited)
    assert reminders.queue_due(db, invited + 23 * H) == 0
    assert reminders.queue_due(db, invited + 25 * H) == 1


def test_an_invitation_that_has_not_gone_out_is_not_followed_by_another(db, people):
    events.create(db, people["nora"], spec(db), now=NOW)
    db.commit()
    assert reminders.queue_due(db, START - 2 * D) == 0


def test_nobody_is_asked_again_when_it_is_full(db, people):
    plan(db, people, max_people=2)
    assert reminders.queue_due(db, START - 2 * D) == 0


def test_only_those_invited_are_asked_again(db, people):
    ids = frozenset({people["tom"].id, people["mia"].id, people["bea"].id})
    plan(db, people, user_ids=ids)
    assert reminders.queue_due(db, START - 2 * D) == 0


def test_asking_again_is_no_news_once_answered_or_cancelled(db, people, film):
    at = START - 2 * D
    reminders.queue_due(db, at)
    assert made(db, people["sam"], events.ASKED_AGAIN, at)
    events.cancel(db, people["nora"], film, "x", now=at)
    db.commit()
    assert not made(db, people["sam"], events.ASKED_AGAIN, at)


# --- before the start --------------------------------------------------------------------


def test_who_comes_is_reminded_once_three_hours_before(db, people, film):
    at = START - 3 * H
    assert reminders.queue_due(db, at - timedelta(minutes=1)) == 1  # Sam is asked again
    assert reminders.queue_due(db, at) == 3
    assert reminders.queue_due(db, at + H) == 0
    assert told(db, people, events.SOON) == ["mia", "nora", "tom"]
    assert "They said yes" in made(db, people["tom"], events.SOON, at)["facts"]
    assert "They are the host. People coming" in made(db, people["nora"], events.SOON, at)["facts"]
    maybe = made(db, people["mia"], events.SOON, at)
    assert "Ask if they are coming" in maybe["facts"]
    assert maybe["keys"]
    assert not made(db, people["tom"], events.SOON, START)


def test_how_early_is_a_setting(db, people, film):
    db.add(ConfigKV(key=SETTINGS_KEY, value_json={"reminds_before_hours": 6}))
    db.commit()
    reminders.queue_due(db, START - 6 * H)
    assert told(db, people, events.SOON) == ["mia", "nora", "tom"]


def test_who_answers_after_the_reminder_time_gets_none(db, people, film):
    events.answer(db, people["sam"], film, "yes", now=START - 2 * H)
    db.commit()
    reminders.queue_due(db, START - H)
    assert told(db, people, events.SOON) == ["mia", "nora", "tom"]


def test_a_reminder_is_dropped_after_a_no_a_move_or_a_cancellation(db, people, film):
    at = START - 3 * H
    reminders.queue_due(db, at)
    events.answer(db, people["tom"], film, "no", now=at)
    db.commit()
    assert not made(db, people["tom"], events.SOON, at)
    assert made(db, people["mia"], events.SOON, at)
    events.change(db, people["nora"], film, spec(db, START + D), now=at)
    db.commit()
    assert not made(db, people["mia"], events.SOON, at)


def test_an_event_that_moves_is_reminded_of_before_its_new_start(db, people, film):
    reminders.queue_due(db, START - 3 * H)
    events.change(db, people["nora"], film, spec(db, START + D), now=START - 2 * H)
    db.commit()
    assert reminders.queue_due(db, START - H) == 0
    assert reminders.queue_due(db, START + D - 3 * H) == 3
    events.cancel(db, people["nora"], film, "x", now=START + D - 2 * H)
    db.commit()
    assert not made(db, people["mia"], events.SOON, START + D - 2 * H)


def test_a_change_after_the_reminder_time_is_the_reminder(db, people, film):
    """Moved to start in two hours: who is told of that needs no second message."""
    at = START - 6 * H
    events.change(db, people["nora"], film, spec(db, at + 2 * H), now=at)
    db.commit()
    reminders.queue_due(db, at)
    assert told(db, people, events.SOON) == ["nora"]  # she moved it, so nobody told her


@pytest.mark.quiet_hours
def test_before_an_early_event_the_reminder_goes_out_the_evening_before(db, people):
    breakfast = datetime(2027, 3, 12, 8, tzinfo=UTC)
    event = plan(db, people, breakfast)
    evening = datetime(2027, 3, 11, 21, tzinfo=UTC)
    assert reminders.reminder_time(db, event) == evening
    reminders.queue_due(db, evening)
    assert latest(db, people["tom"], events.SOON).send_at == evening
    # At 10:00, the end of the quiet hours at 08:00 is early enough.
    events.change(db, people["nora"], event, spec(db, breakfast + 2 * H), now=evening)
    db.commit()
    assert reminders.reminder_time(db, event) == breakfast - H
    reminders.queue_due(db, breakfast - H)
    assert latest(db, people["tom"], events.SOON).send_at == breakfast


# --- someone drops out -------------------------------------------------------------------


def test_the_host_hears_of_a_no_in_the_last_day(db, people, film):
    events.answer(db, people["tom"], film, "yes", 2, now=START - 30 * H)
    events.answer(db, people["mia"], film, "no", now=START - 25 * H)
    db.commit()
    assert told(db, people, events.DROPPED_OUT) == []
    events.answer(db, people["tom"], film, "no", now=START - 20 * H)
    db.commit()
    assert told(db, people, events.DROPPED_OUT) == ["nora"]
    said = made(db, people["nora"], events.DROPPED_OUT, START - 20 * H)["facts"]
    assert "Tom had said yes" in said
    assert "with the host and all guests: 1" in said
    assert "aren't coming either: 2" in said


def test_a_first_no_the_same_no_and_the_hosts_own_tell_nobody(db, people, film):
    for who in ("sam", "bea", "nora"):
        events.answer(db, people[who], film, "no", now=START - H)
    db.commit()
    assert told(db, people, events.DROPPED_OUT) == []


def test_the_host_hears_nothing_when_they_come_after_all(db, people, film):
    at = START - 5 * H
    events.answer(db, people["tom"], film, "no", now=at)
    events.answer(db, people["tom"], film, "yes", now=at)
    db.commit()
    assert not made(db, people["nora"], events.DROPPED_OUT, at)
    first = latest(db, people["nora"], events.DROPPED_OUT)
    events.answer(db, people["tom"], film, "no", now=at)
    db.commit()
    assert made(db, people["nora"], events.DROPPED_OUT, at)
    tz = community.timezone(db)
    assert not messages.dropped_out(db, first, at, tz)  # the newer one says it


def test_the_chat_says_truly_whether_the_host_is_told(db, people, film):
    def say(answer: str, now) -> str:
        return chat.give_answer(db, people["tom"], film, answer, None, now)

    assert "Nora, the host, can see it on the Events page" in say("no", START - 3 * D)
    assert "can see it" in say("yes", START - 5 * H)
    assert "Nora, the host, is told" in say("no", START - 5 * H)


# --- who has an invitation and hasn't answered ---------------------------------------------


def test_who_has_not_answered_hears_of_a_new_time_and_of_a_cancellation(db, people, film):
    at = START - 4 * D
    events.change(db, people["nora"], film, spec(db, START + H), now=at)
    db.commit()
    assert told(db, people, events.CHANGED) == ["bea", "mia", "sam", "tom"]
    said = made(db, people["sam"], events.CHANGED, at)
    assert "hasn't answered yet" in said["facts"]
    assert said["keys"]
    assert "keys" not in made(db, people["tom"], events.CHANGED, at)
    events.cancel(db, people["nora"], film, "x", now=at)
    db.commit()
    assert told(db, people, events.CANCELLED) == ["mia", "sam", "tom"]


def test_a_declined_event_brings_no_reminders(db, people, film):
    for hours in range(72, 0, -1):
        reminders.queue_due(db, START - hours * H)
    events.cancel(db, people["nora"], film, "x", now=START - H)
    db.commit()
    kinds = {n.kind for n in db.scalars(select(Notification)) if n.user_id == people["bea"].id}
    assert kinds == {events.INVITED}
