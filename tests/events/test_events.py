"""The event and its rules.

Who may create, change, cancel and answer an event, for a member, the host, a board
member, an admin and a visitor (who has none of the rights); that the rights are the
roles', not their names; who is invited; that answers end when the event starts, are
only one's own and replace each other; that places are never given twice, also when two
people answer at the same moment; that an event is cancelled, never deleted, and keeps
its answers; and that each change publishes an event once committed.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from tests.conftest import SERVER

from app.base import community, members
from app.base import events as bus
from app.base.models import RolePermission, Space
from app.events import events
from app.events.events import EventError, EventSpec, Full, NotAllowed
from app.events.models import Event, EventAnswer
from app.events.permissions import CREATE_EVENTS

NOW = datetime(2027, 3, 10, 12, tzinfo=UTC)
FRIDAY = datetime(2027, 3, 12, 19, tzinfo=UTC)
LINK = "https://meet.example.test/abc"


@pytest.fixture
def people(db, log_signer):
    """Nora hosts; Tom and Mia are members, Bea is on the board, Ada is an admin, Vic a
    visitor."""
    made = {
        "nora": members.add_member(db, f"@nora:{SERVER}", "Nora", signer=log_signer),
        "tom": members.add_member(db, f"@tom:{SERVER}", "Tom", signer=log_signer),
        "mia": members.add_member(db, f"@mia:{SERVER}", "Mia", signer=log_signer),
        "bea": members.add_member(db, f"@bea:{SERVER}", "Bea", ("board",), signer=log_signer),
        "ada": members.add_member(db, f"@ada:{SERVER}", "Ada", ("admin",), signer=log_signer),
        "vic": members.add_member(db, f"@vic:{SERVER}", "Vic", first_role="visitor"),
    }
    db.commit()
    return made


@pytest.fixture
def theatre(db, people) -> Space:
    space = Space(property_id=community.main_property(db).id, slug="theatre", name="Theatre")
    db.add(space)
    db.commit()
    return space


def spec(space: Space | None = None, **kw) -> EventSpec:
    given = {"title": "Film night", "starts_at": FRIDAY, **kw}
    if space is not None:
        given["space_id"] = space.id
    elif "call_link" not in given:
        given["call_link"] = LINK
    return EventSpec(**given)


def new(db, host, **kw) -> Event:
    event = events.create(db, host, spec(**kw), now=NOW)
    db.commit()
    return event


def refused(fn, *args, **kwargs) -> bool:
    try:
        fn(*args, **kwargs)
    except NotAllowed:
        return True
    return False


EVERYONE = ("nora", "tom", "bea", "ada", "vic")


# --- who may -----------------------------------------------------------------------------


@pytest.mark.parametrize("who", EVERYONE)
def test_every_member_creates_an_event_and_a_visitor_does_not(db, people, who):
    assert refused(events.create, db, people[who], spec(), now=NOW) == (who == "vic")


@pytest.mark.parametrize("who", EVERYONE)
def test_the_host_the_board_and_admins_change_and_cancel(db, people, who):
    event = new(db, people["nora"])
    may = who in ("nora", "bea", "ada")
    changed = spec(title="Quiz night")
    assert refused(events.change, db, people[who], event, changed, now=NOW) != may
    assert refused(events.cancel, db, people[who], event, "No projector", now=NOW) != may
    assert event.is_cancelled == may
    assert (event.title == "Quiz night") == may


@pytest.mark.parametrize("who", EVERYONE)
def test_every_member_answers_and_a_visitor_does_not(db, people, who):
    event = new(db, people["nora"])
    assert refused(events.answer, db, people[who], event, "yes", now=NOW) == (who == "vic")


def test_the_right_counts_not_the_role(db, people):
    role = members.role_by_slug(db, "member")
    db.execute(
        delete(RolePermission).where(
            RolePermission.role_id == role.id, RolePermission.permission == CREATE_EVENTS
        )
    )
    db.commit()
    db.expire_all()
    assert refused(events.create, db, people["nora"], spec(), now=NOW)


def test_a_deactivated_member_does_nothing(db, people, log_signer):
    event = new(db, people["nora"])
    members.deactivate(db, people["nora"], signer=log_signer, channel="cli")
    nora = people["nora"]
    assert refused(events.create, db, nora, spec(), now=NOW)
    assert refused(events.answer, db, nora, event, "no", now=NOW)
    assert refused(events.cancel, db, nora, event, "x", now=NOW)


# --- what an event needs --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("wrong", "field"),
    [
        ({"title": "  "}, "title"),
        ({"starts_at": NOW - timedelta(minutes=1)}, "start"),
        ({"ends_at": FRIDAY}, "end"),
        ({"call_link": None}, "space"),
        ({"call_link": "javascript:alert(1)"}, "call_link"),
        ({"call_link": "https://"}, "call_link"),
        ({"call_link": "https://meet.example.test/a b"}, "call_link"),
        ({"call_link": "http://[broken"}, "call_link"),
        ({"space_id": 999}, "space"),
        ({"max_people": 0}, "max_people"),
        ({"role_ids": frozenset({999})}, "invites"),
        ({"user_ids": frozenset({999})}, "invites"),
    ],
)
def test_what_is_wrong_is_said_at_its_field(db, people, wrong, field):
    with pytest.raises(EventError) as e:
        events.create(db, people["nora"], spec(**wrong), now=NOW)
    assert e.value.field == field


def test_it_can_last_several_days_in_a_space_and_the_host_comes(db, people, theatre):
    event = new(db, people["nora"], space=theatre, ends_at=FRIDAY + timedelta(days=2))
    assert events.place(event) == "Theatre"
    assert events.headcount(event) == 1
    assert events.answer_of(event, people["nora"]).answer == "yes"


def test_an_archived_space_is_not_chosen_but_an_event_there_can_still_change(db, people, theatre):
    event = new(db, people["nora"], space=theatre)
    theatre.archived_at = NOW
    db.commit()
    with pytest.raises(EventError):
        events.create(db, people["nora"], spec(theatre), now=NOW)
    events.change(db, people["nora"], event, spec(theatre, title="Quiz night"), now=NOW)
    assert event.title == "Quiz night"


def test_the_agenda_keeps_its_lines(db, people):
    event = new(db, people["nora"], agenda="  Food first  \r\nThen the film\n\n")
    assert event.agenda == "Food first\nThen the film"


# --- who is invited -------------------------------------------------------------------------


def test_a_board_meeting_is_answered_only_by_the_board_and_its_host(db, people):
    board = members.role_by_slug(db, "board")
    event = new(db, people["nora"], role_ids=frozenset({board.id}))
    events.answer(db, people["bea"], event, "yes", now=NOW)
    events.answer(db, people["nora"], event, "maybe", now=NOW)
    assert refused(events.answer, db, people["tom"], event, "yes", now=NOW)
    assert event in events.coming(db, NOW)  # Tom still sees it


def test_some_people_are_invited_by_name(db, people):
    event = new(db, people["nora"], user_ids=frozenset({people["tom"].id}))
    events.answer(db, people["tom"], event, "yes", now=NOW)
    assert refused(events.answer, db, people["mia"], event, "yes", now=NOW)


def test_a_visitor_is_not_invited(db, people):
    with pytest.raises(EventError):
        new(db, people["nora"], user_ids=frozenset({people["vic"].id}))


def test_whoever_answered_stays_invited_when_it_is_narrowed(db, people):
    event = new(db, people["nora"])
    events.answer(db, people["tom"], event, "yes", now=NOW)
    only_mia = spec(user_ids=frozenset({people["mia"].id}))
    events.change(db, people["nora"], event, only_mia, now=NOW)
    events.answer(db, people["tom"], event, "no", now=NOW)
    assert refused(events.answer, db, people["bea"], event, "yes", now=NOW)


# --- answers ----------------------------------------------------------------------------------


def test_one_current_answer_with_guests_counted(db, people):
    event = new(db, people["nora"])
    events.answer(db, people["tom"], event, "yes", 2, now=NOW)
    assert events.headcount(event) == 4
    events.answer(db, people["tom"], event, "yes", now=NOW)  # one tap keeps the guests
    assert events.headcount(event) == 4
    events.answer(db, people["tom"], event, "maybe", now=NOW)
    assert events.headcount(event) == 1
    mine = db.scalars(select(EventAnswer).where(EventAnswer.user_id == people["tom"].id)).one()
    assert (mine.answer, mine.guests) == ("maybe", 0)


@pytest.mark.parametrize("said", ["", "YES", "perhaps"])
def test_no_other_answers(db, people, said):
    with pytest.raises(EventError):
        events.answer(db, people["tom"], new(db, people["nora"]), said, now=NOW)


def test_no_guests_where_the_host_wants_none(db, people):
    event = new(db, people["nora"], guests_allowed=False)
    with pytest.raises(EventError):
        events.answer(db, people["tom"], event, "yes", 1, now=NOW)
    events.answer(db, people["tom"], event, "yes", 0, now=NOW)
    assert events.headcount(event) == 2


def test_after_the_start_nobody_answers(db, people):
    event = new(db, people["nora"])
    events.answer(db, people["tom"], event, "yes", now=FRIDAY - timedelta(seconds=1))
    for who in ("tom", "nora", "mia"):
        with pytest.raises(EventError, match="has started"):
            events.answer(db, people[who], event, "no", now=FRIDAY)
    assert events.headcount(event) == 2


def test_a_full_event_refuses_the_next_yes(db, people):
    event = new(db, people["nora"], max_people=3)
    with pytest.raises(Full, match="only 2 places"):
        events.answer(db, people["tom"], event, "yes", 2, now=NOW)
    events.answer(db, people["tom"], event, "yes", 1, now=NOW)
    with pytest.raises(Full, match="full"):
        events.answer(db, people["mia"], event, "yes", now=NOW)
    events.answer(db, people["mia"], event, "maybe", now=NOW)
    with pytest.raises(Full):
        events.answer(db, people["tom"], event, "yes", 2, now=NOW)
    events.answer(db, people["tom"], event, "yes", 0, now=NOW)  # fewer is always fine
    events.answer(db, people["mia"], event, "yes", now=NOW)
    assert events.headcount(event) == 3


def test_two_answers_at_the_same_moment_dont_share_the_last_place(app, db, people):
    event = new(db, people["nora"], max_people=2)
    ready, said = threading.Barrier(2), {}

    def reply(who: str) -> None:
        with app.state.sessionmaker() as own:
            member, one = members.get(own, people[who].id), events.get(own, event.id)
            assert events.headcount(one) == 1  # both have seen a free place
            ready.wait(timeout=10)
            try:
                events.answer(own, member, one, "yes", now=NOW)
                own.commit()
                said[who] = "in"
            except Full:
                own.rollback()
                said[who] = "full"

    threads = [threading.Thread(target=reply, args=(w,)) for w in ("tom", "mia")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert sorted(said.values()) == ["full", "in"]
    db.expire_all()
    assert events.headcount(db.get(Event, event.id)) == 2


# --- changing and cancelling ------------------------------------------------------------------


def test_moving_it_keeps_the_answers(db, people):
    event = new(db, people["nora"])
    events.answer(db, people["tom"], event, "yes", 1, now=NOW)
    events.change(db, people["nora"], event, spec(starts_at=FRIDAY + timedelta(days=1)), now=NOW)
    assert events.headcount(event) == 3


def test_there_are_never_fewer_places_than_people(db, people):
    event = new(db, people["nora"])
    events.answer(db, people["tom"], event, "yes", 1, now=NOW)
    with pytest.raises(EventError, match="3 people"):
        events.change(db, people["nora"], event, spec(max_people=2), now=NOW)
    db.rollback()
    events.answer(db, people["tom"], event, "yes", 1, now=NOW)
    events.change(db, people["nora"], event, spec(max_people=3), now=NOW)
    assert event.max_people == 3


def test_while_it_is_on_its_end_can_change_but_not_once_it_is_over(db, people):
    event = new(db, people["nora"], ends_at=FRIDAY + timedelta(hours=2))
    during = FRIDAY + timedelta(hours=1)
    longer = spec(ends_at=FRIDAY + timedelta(hours=4))
    events.change(db, people["nora"], event, longer, now=during)
    after = FRIDAY + timedelta(hours=5)
    with pytest.raises(EventError, match="over"):
        events.change(db, people["nora"], event, longer, now=after)
    with pytest.raises(EventError, match="over"):
        events.cancel(db, people["nora"], event, "late", now=after)


def test_cancelled_with_a_reason_and_never_deleted(db, people):
    event = new(db, people["nora"])
    events.answer(db, people["tom"], event, "yes", now=NOW)
    with pytest.raises(EventError):
        events.cancel(db, people["nora"], event, "  ", now=NOW)
    events.cancel(db, people["nora"], event, "No projector", now=NOW)
    db.commit()
    assert (event.cancel_reason, len(event.answers)) == ("No projector", 2)
    for act in (
        lambda: events.answer(db, people["tom"], event, "no", now=NOW),
        lambda: events.change(db, people["nora"], event, spec(), now=NOW),
        lambda: events.cancel(db, people["nora"], event, "again", now=NOW),
    ):
        with pytest.raises(EventError, match="cancelled"):
            act()
        db.rollback()
    assert events.coming(db, NOW) == []
    assert events.called_off(db, NOW) == [event]


# --- reading ----------------------------------------------------------------------------------


def test_without_an_end_it_counts_until_its_day_is_over(db, people):
    event = new(db, people["nora"])
    late = FRIDAY + timedelta(hours=3)
    assert events.coming(db, late) == [event]
    assert events.past(db, 10, late) == []
    next_day = FRIDAY + timedelta(hours=5)
    assert events.coming(db, next_day) == []
    assert events.past(db, 10, next_day) == [event]


def test_a_long_event_is_coming_until_it_ends(db, people):
    event = new(db, people["nora"], ends_at=FRIDAY + timedelta(days=3))
    assert events.coming(db, FRIDAY + timedelta(days=2)) == [event]
    assert events.past(db, 10, FRIDAY + timedelta(days=3)) == [event]


# --- the database itself ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE event SET title = ' '",
        "UPDATE event SET ends_at = starts_at",
        "UPDATE event SET call_link = NULL",
        "UPDATE event SET max_people = 0",
        "UPDATE event SET cancelled_at = now()",
        "UPDATE event_answer SET answer = 'never'",
        "UPDATE event_answer SET guests = -1",
        "UPDATE event_answer SET answer = 'no', guests = 1",
        "INSERT INTO event_answer SELECT * FROM event_answer",
        "INSERT INTO event_invite (event_id) SELECT id FROM event",
        "DELETE FROM event",
    ],
)
def test_the_database_refuses_what_makes_no_sense(db, people, change):
    new(db, people["nora"])
    with pytest.raises(IntegrityError):
        db.execute(text(change))


# --- telling the other parts ----------------------------------------------------------------------


def test_each_change_publishes_an_event_once_committed(db, people):
    heard = []
    stop = bus.subscribe(lambda e: heard.append(e.kind))
    try:
        event = events.create(db, people["nora"], spec(), now=NOW)
        assert heard == []
        db.commit()
        events.answer(db, people["tom"], event, "yes", now=NOW)
        db.commit()
        events.change(db, people["nora"], event, spec(), now=NOW)  # nothing changed
        db.commit()
        events.change(db, people["nora"], event, spec(title="Quiz"), now=NOW)
        db.commit()
        events.cancel(db, people["nora"], event, "x", now=NOW)
        db.rollback()
        events.cancel(db, people["nora"], event, "x", now=NOW)
        db.commit()
    finally:
        stop()
    assert heard == ["event.created", "event.answered", "event.changed", "event.cancelled"]


def test_the_export_has_what_is_mine(db, people):
    hosted = new(db, people["nora"], agenda="Bring cake")
    new(db, people["mia"], title="Not Nora's")
    events.answer(db, people["tom"], hosted, "yes", 1, now=NOW)
    (nora,) = events.export(db, people["nora"])["events"]
    assert (nora["hosted_by_me"], nora["agenda"], nora["my_answer"]) == (True, "Bring cake", "yes")
    (tom,) = events.export(db, people["tom"])["events"]
    assert (tom["hosted_by_me"], tom["agenda"], tom["my_guests"]) == (False, None, 1)
