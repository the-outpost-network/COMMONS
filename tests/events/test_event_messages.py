"""Who hears of a changed or cancelled event, what they are told, and that a message
that is no longer news is dropped."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from tests.conftest import SERVER

from app.base import community, members
from app.base.models import Space
from app.events import events, messages
from app.events.events import EventSpec
from app.notifications.models import Notification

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


def told(db, people) -> dict[str, set[str]]:
    names = {p.id: n for n, p in people.items()}
    out: dict[str, set[str]] = {}
    for n in db.scalars(select(Notification).where(Notification.subject_kind == "event")):
        out.setdefault(n.kind, set()).add(names[n.user_id])
    return out


def facts(db, who, now=NOW) -> str | None:
    n = db.scalars(
        select(Notification)
        .where(Notification.user_id == who.id, Notification.subject_kind == "event")
        .order_by(Notification.id.desc())
    ).first()
    return messages.MESSAGES[n.kind](db, n, now, community.timezone(db)).get("facts")


def test_answering_and_creating_tell_nobody(db, people, film):
    assert told(db, people) == {}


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
