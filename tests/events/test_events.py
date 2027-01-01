"""The event and its rules.

Who may create, change, cancel and answer an event, for a member, the host, a board
member, an admin and a visitor (who has none of the rights); that the rights are the
roles', not their names; who is invited; that answers end when the event starts, are
only one's own and replace each other; that places are never given twice, also when two
people answer at the same moment; that a space holds one event at a time; that an event
is cancelled, never deleted, and keeps its answers; and that each change
publishes an event once committed.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from importlib import import_module

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from tests.conftest import SERVER

from app.base import community, members
from app.base import events as bus
from app.base.models import ConfigKV, RolePermission, Space
from app.events import events
from app.events.events import EventError, EventSpec, Full, NotAllowed, SpaceTaken
from app.events.models import Event, EventAnswer
from app.events.permissions import CREATE_EVENTS
from app.events.settings import SETTINGS_KEY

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


# --- the space ------------------------------------------------------------------------------

H = timedelta(hours=1)


@pytest.mark.parametrize(
    ("start", "end", "free"),
    [
        (FRIDAY - 2 * H, None, True),  # over when the film begins
        (FRIDAY - H, None, False),
        (FRIDAY - 3 * H, FRIDAY + 5 * H, False),
        (FRIDAY + H, FRIDAY + 2 * H, False),
        (FRIDAY + 3 * H, None, True),  # begins when the film is over
    ],
)
def test_a_space_is_taken_by_one_event_at_a_time(db, people, theatre, start, end, free):
    new(db, people["nora"], space=theatre, ends_at=FRIDAY + 3 * H)
    quiz = spec(theatre, title="Quiz", starts_at=start, ends_at=end)
    if free:
        events.create(db, people["tom"], quiz, now=NOW)
        return
    with pytest.raises(SpaceTaken) as e:
        events.create(db, people["tom"], quiz, now=NOW)
    assert e.value.field == "space"
    assert "“Film night”, Fri 12 Mar 2027, 19:00\u201322:00, hosted by Nora" in str(e.value)


def test_another_space_or_only_a_call_is_never_in_the_way(db, people, theatre):
    sauna = Space(property_id=theatre.property_id, slug="sauna", name="Sauna")
    db.add(sauna)
    db.commit()
    new(db, people["nora"], space=theatre)
    new(db, people["tom"], space=sauna)
    for _ in range(2):
        assert new(db, people["mia"]).space_until is None


@pytest.mark.parametrize(("value", "hours"), [(None, 2), ({"open_event_hours": 4}, 4)])
def test_without_an_end_it_is_taken_for_some_hours(db, people, theatre, value, hours):
    if value:
        db.add(ConfigKV(key=SETTINGS_KEY, value_json=value))
        db.commit()
    film = new(db, people["nora"], space=theatre)
    assert (film.ends_at, film.space_until) == (None, FRIDAY + hours * H)
    with pytest.raises(SpaceTaken):
        new(db, people["tom"], space=theatre, starts_at=film.space_until - timedelta(minutes=1))
    db.rollback()
    new(db, people["tom"], space=theatre, starts_at=film.space_until)


def test_past_midnight_the_day_is_said_too(db, people, theatre):
    film = new(db, people["nora"], space=theatre, starts_at=FRIDAY + 4 * H)
    assert events.reserved(db, film) == "Theatre is reserved until Sat 13 Mar 2027, 01:00."


def test_moving_the_event_moves_the_reservation(db, people, theatre):
    film = new(db, people["nora"], space=theatre)
    later = spec(theatre, starts_at=FRIDAY + H)  # over its own old time
    events.change(db, people["nora"], film, later, now=NOW)
    db.commit()
    assert film.space_until == FRIDAY + 3 * H
    new(db, people["tom"], space=theatre, starts_at=FRIDAY - H)  # the old time is free
    with pytest.raises(SpaceTaken):
        new(db, people["tom"], space=theatre, starts_at=FRIDAY + 2 * H)
    db.rollback()
    with pytest.raises(SpaceTaken):
        events.change(db, people["nora"], film, spec(theatre), now=NOW)
    db.rollback()
    assert film.starts_at == FRIDAY + H
    events.change(db, people["nora"], film, spec(), now=NOW)  # only a call now
    db.commit()
    assert film.space_until is None
    new(db, people["tom"], space=theatre, starts_at=FRIDAY + 2 * H)


def test_cancelling_frees_the_space(db, people, theatre):
    film = new(db, people["nora"], space=theatre)
    events.cancel(db, people["nora"], film, "No projector", now=NOW)
    db.commit()
    new(db, people["tom"], space=theatre)


def test_another_title_leaves_the_reservation_as_it_is(db, people, theatre):
    film = new(db, people["nora"], space=theatre)
    db.add(ConfigKV(key=SETTINGS_KEY, value_json={"open_event_hours": 5}))
    db.commit()
    new(db, people["tom"], space=theatre, starts_at=FRIDAY + 2 * H)
    events.change(db, people["nora"], film, spec(theatre, title="Quiz night"), now=NOW)
    assert film.space_until == FRIDAY + 2 * H


def test_of_many_in_the_way_a_few_are_named(db, people, theatre):
    for day in range(5):
        new(db, people["nora"], space=theatre, starts_at=FRIDAY + timedelta(days=day))
    with pytest.raises(SpaceTaken, match="and 2 more") as e:
        new(db, people["tom"], space=theatre, ends_at=FRIDAY + timedelta(days=6))
    assert str(e.value).count("Film night") == 3


def test_two_people_at_the_same_moment_dont_both_get_the_space(app, db, people, theatre):
    ready, got = threading.Barrier(2), {}
    wanted = spec(theatre)

    def take(who: str) -> None:
        with app.state.sessionmaker() as own:
            host = members.get(own, people[who].id)
            events.check_spec(own, wanted, now=NOW)  # both have seen that it is free
            ready.wait(timeout=10)
            try:
                events.create(own, host, wanted, now=NOW)
                own.commit()
                got[who] = "has it"
            except SpaceTaken:
                own.rollback()
                got[who] = "taken"

    threads = [threading.Thread(target=take, args=(w,)) for w in ("tom", "mia")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert sorted(got.values()) == ["has it", "taken"]


def test_the_database_keeps_two_events_out_of_one_space(db, people, theatre):
    new(db, people["nora"], space=theatre)
    quiz = new(db, people["tom"], space=theatre, starts_at=FRIDAY + 2 * H)
    with pytest.raises(IntegrityError, match="ex_event_space_overlap"):
        db.execute(
            text("UPDATE event SET starts_at = :t WHERE id = :id"),
            {"t": FRIDAY + H, "id": quiz.id},
        )


def test_events_from_before_that_overlap_keep_the_first_ones_space(db, people, theatre):
    """What the migration does with the events that are there."""
    for constraint in ("ex_event_space_overlap", "ck_event_space_until"):
        db.execute(text(f"ALTER TABLE event DROP CONSTRAINT {constraint}"))
    first = new(db, people["nora"], space=theatre)
    after = new(db, people["nora"], space=theatre, starts_at=FRIDAY + 3 * H, ends_at=FRIDAY + 5 * H)
    clash = new(db, people["nora"], space=theatre, starts_at=FRIDAY + 6 * H)
    call = new(db, people["nora"])
    db.execute(text("UPDATE event SET space_until = NULL"))
    db.execute(
        text("UPDATE event SET starts_at = :t WHERE id = :id"), {"t": FRIDAY + H, "id": clash.id}
    )
    import_module("migrations.versions.0034_event_space")._give_the_spaces(db.connection())
    db.expire_all()
    assert [e.space_until for e in (first, after, clash, call)] == [
        FRIDAY + 2 * H, FRIDAY + 5 * H, None, None,
    ]  # fmt: skip
    events.change(
        db, people["nora"], clash, spec(theatre, starts_at=FRIDAY + H, title="Quiz"), now=NOW
    )
    assert (clash.title, clash.space_until) == ("Quiz", None)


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
