"""The rental tools in the chat: what the model can do and see, always as the member."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import select
from tests.conftest import INTERNAL_TOKEN, SERVER, calls, says

from app.base import members
from app.base.models import utcnow
from app.i18n import en
from app.rentals import chat_rental, rentables
from app.rentals import rentals as cal
from app.rentals.models import Rental

NORA = f"@nora:{SERVER}"
ANA = f"@ana:{SERVER}"
ROOM = f"!dm:{SERVER}"
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}


@pytest.fixture
def things(db):
    for name, type_, where in (
        ("Ladder", "tool", None),
        ("Drill", "tool", None),
        ("Car", "vehicle", "the barn"),
        ("Saw", "tool", None),
    ):
        rentables.create(db, rentables.ThingSpec(name=name, type=type_, location=where))
    db.commit()
    return {t.slug: t for t in rentables.list_active(db)}


@pytest.fixture
def ana(db):
    m = members.add_member(db, ANA, "Ana")
    db.commit()
    return m


def use(client, fake_model, tool: str, sender: str = NORA, **args) -> str:
    """The model calls `tool` once for `sender`; what the tool told the model."""
    fake_model.steps.clear()
    fake_model.take(calls(tool, **args), says("Done."))
    r = client.post(
        "/internal/assistant",
        json={"sender": sender, "room_id": ROOM, "text": "…"},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    return fake_model.tool_results()[-1]


def day(offset: int) -> date:
    """A day from today (UTC: the tests seed no community time zone)."""
    return datetime.now(UTC).date() + timedelta(days=offset)


def at(d: date, hour: int) -> str:
    return f"{d:%Y-%m-%d} {hour:02d}:00"


def rentals(db) -> list[Rental]:
    db.expire_all()
    return list(db.scalars(select(Rental).order_by(Rental.id)))


# --- rent ------------------------------------------------------------------------------


def test_rent_now_without_an_end_and_give_back(client, db, nora, ana, things, fake_model):
    result = use(client, fake_model, "rent", thing="saw", start="now")
    # No end given: the community's rental length ends it, and the reply says when
    # (with the day, when the two hours go past midnight).
    assert re.match(r"Rented for you: Saw, until (\w+ \d+ \w+ \d{4}, )?\d\d:\d\d\. ", result)
    assert result.endswith(en.CHAT_RENT_LONGER_HINT)
    [b] = rentals(db)
    assert (b.user_id, b.channel) == (nora.id, "matrix")
    assert b.ends_at == b.starts_at + timedelta(hours=2)
    assert b.starts_at <= utcnow()

    # Nobody takes it over: Ana is told who has it.
    taken = use(client, fake_model, "rent", ANA, thing="saw", start="now")
    assert taken.startswith("Saw is rented by Nora then")
    assert len(rentals(db)) == 1

    assert use(client, fake_model, "end_rental", thing="saw").startswith("Thanks, Saw is back")
    assert rentals(db)[0].returned_at is not None


def test_rent_later_with_note_and_destination(client, db, nora, things, fake_model):
    tomorrow = day(1)
    result = use(client, fake_model, "rent", thing="the car", start=at(tomorrow, 9),
                 until=at(tomorrow, 13), note="shopping", destination="town")  # fmt: skip
    assert ", going to town (shopping)" in result
    [b] = rentals(db)
    assert b.starts_at == datetime.combine(tomorrow, time(9), UTC)
    assert b.ends_at == datetime.combine(tomorrow, time(13), UTC)
    assert (b.destination, b.note) == ("town", "shopping")


def test_only_a_vehicle_has_a_destination(client, db, nora, things, fake_model):
    use(client, fake_model, "rent", thing="drill", start=at(day(5), 10),
        until=at(day(5), 12), destination="town")  # fmt: skip
    assert rentals(db)[0].destination is None


def test_a_taken_time_names_the_holder_and_the_next_free_time(
    client, db, nora, ana, things, fake_model
):
    a, b = cal.day_range(day(20), day(22), UTC)
    cal.rent(db, ana, things["ladder"], a, b, channel="web")
    db.commit()
    result = use(client, fake_model, "rent", thing="ladder", start=at(day(21), 0),
                 until=at(day(24), 0))  # fmt: skip
    assert "Ladder is rented by Ana then" in result
    assert "Nothing was rented. It is free " in result
    assert len(rentals(db)) == 1


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ({"thing": "boat", "start": "now"}, 'Nothing to rent is called "boat".'),
        ({"thing": "saw", "start": "tomorrow"}, '"tomorrow"'),
        ({"thing": "saw", "start": "2027-02-31 10:00"}, "2027-02-31"),
    ],
)
def test_unknown_things_and_unreadable_times_rent_nothing(
    client, db, nora, things, fake_model, args, expected
):
    assert expected in use(client, fake_model, "rent", **args)
    assert rentals(db) == []


def test_an_archived_thing_cannot_be_rented(client, db, nora, things, fake_model):
    rentables.archive(db, things["saw"])
    db.commit()
    assert use(client, fake_model, "rent", thing="saw", start="now") == (
        "Saw can't be rented any more."
    )
    assert rentals(db) == []


def test_there_is_no_way_to_rent_for_someone_else(client, db, nora, ana, things, fake_model):
    use(client, fake_model, "rent", thing="saw", start="now", member=ANA)
    assert rentals(db)[0].user_id == nora.id


# --- my rentals, things to rent, look up -------------------------------------------------


def test_rent_names_the_things_there_are(client, db, nora, things, fake_model):
    use(client, fake_model, "things_to_rent")
    assert "Ladder, Drill, Car, Saw." in fake_model.described["rent"]


def test_my_rentals_and_things_to_rent(client, db, nora, ana, things, fake_model):
    assert use(client, fake_model, "my_rentals") == en.CHAT_RENT_MINE_NONE
    use(client, fake_model, "rent", thing="ladder", start=at(day(3), 10), until=at(day(3), 12))
    use(client, fake_model, "rent", ANA, thing="saw", start="now")
    mine = use(client, fake_model, "my_rentals")
    assert mine.startswith("Your rentals:\n- #")
    assert "Ladder" in mine
    assert "Saw" not in mine
    listed = use(client, fake_model, "things_to_rent")
    assert "- Car (vehicle, kept in the barn)." in listed
    assert "Ana has the Saw" in listed


def test_look_up_says_who_has_a_thing_and_who_had_it_last(
    client, db, nora, ana, things, fake_model
):
    assert use(client, fake_model, "look_up", words="saw") == (
        "Saw (tool). Nobody has the Saw right now."
    )
    use(client, fake_model, "rent", ANA, thing="saw", start="now")
    assert "Ana has the Saw" in use(client, fake_model, "look_up", words="the saw")
    use(client, fake_model, "end_rental", ANA, thing="saw")
    after = use(client, fake_model, "look_up", words="who has the saw?")
    assert "Nobody has the Saw right now. Ana had it last, until" in after


# --- end and change: only one's own ---------------------------------------------------------


def test_giving_back_needs_your_own_rental(client, db, nora, ana, things, fake_model):
    use(client, fake_model, "rent", ANA, thing="saw", start="now")
    theirs = rentals(db)[0]
    assert use(client, fake_model, "end_rental", thing="saw") == (
        en.CHAT_RENT_NO_RENTAL.format(name="Saw")
    )
    assert use(client, fake_model, "end_rental", thing=f"#{theirs.id}") == (
        en.CHAT_RENT_NOT_YOURS.format(ref=theirs.id)
    )
    assert rentals(db)[0].returned_at is None


def test_cancel_my_rental_and_never_someone_elses(client, db, nora, ana, things, fake_model):
    use(client, fake_model, "rent", thing="ladder", start=at(day(3), 10), until=at(day(3), 12))
    use(client, fake_model, "rent", ANA, thing="drill", start=at(day(4), 10),
        until=at(day(4), 12))  # fmt: skip
    theirs = rentals(db)[1]
    assert use(client, fake_model, "end_rental", thing=str(theirs.id)) == (
        en.CHAT_RENT_NOT_YOURS.format(ref=theirs.id)
    )
    assert use(client, fake_model, "end_rental", thing="ladder").startswith("Cancelled: Ladder")
    mine, theirs = rentals(db)
    assert (mine.cancelled_at is not None, mine.cancelled_by) == (True, nora.id)
    assert theirs.cancelled_at is None


def test_several_rentals_are_listed_to_choose(client, db, nora, things, fake_model):
    for offset in (3, 5):
        use(client, fake_model, "rent", thing="ladder", start=at(day(offset), 10),
            until=at(day(offset), 12))  # fmt: skip
    result = use(client, fake_model, "end_rental", thing="ladder")
    assert result.startswith("You have more than one:")
    assert result.count("- #") == 2
    assert all(b.cancelled_at is None for b in rentals(db))
    first = rentals(db)[0]
    assert use(client, fake_model, "end_rental", thing=f"#{first.id}").startswith(
        "Cancelled: Ladder"
    )


def test_change_the_end_only_while_nobody_else_has_that_time(
    client, db, nora, ana, things, fake_model
):
    use(client, fake_model, "rent", thing="saw", start=at(day(3), 10), until=at(day(3), 12))
    assert use(client, fake_model, "change_rental", thing="saw", until=at(day(3), 14)).startswith(
        "Changed: Saw"
    )
    assert rentals(db)[0].ends_at == datetime.combine(day(3), time(14), UTC)
    start = datetime.combine(day(3), time(15), UTC)
    cal.rent(db, ana, things["saw"], start, start + timedelta(hours=2), channel="web")
    db.commit()
    busy = use(client, fake_model, "change_rental", thing="saw", until=at(day(3), 16))
    assert busy.startswith("Nothing was changed: Saw is")
    before_start = use(client, fake_model, "change_rental", thing="saw", until=at(day(3), 9))
    assert before_start.startswith("Nothing was changed")
    assert rentals(db)[0].ends_at == datetime.combine(day(3), time(14), UTC)


def test_the_rental_tools_are_offered_when_there_are_things(client, db, nora, fake_model):
    fake_model.take(says("Hi."))
    client.post(
        "/internal/assistant",
        json={"sender": NORA, "room_id": ROOM, "text": "hi"},
        headers=AUTH,
    )
    assert "rent" not in fake_model.tools[-1]


# --- names and times ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "name", "same"),
    [
        ("theater", "Theatre", True),
        ("Theatre's", "Theatre", True),
        ("theatres", "Theatre", True),
        ("theatr", "Theatre", True),
        ("workhsop", "Workshop", True),
        ("saws", "Saw", True),
        ("cart", "Car", False),
        ("cat", "Car", False),
        ("shop", "Workshop", False),
    ],
)
def test_names_match_loosely_but_not_too_loosely(said, name, same):
    assert chat_rental.same_word(said, name) is same


def test_two_things_named_asks_which(db, things):
    assert chat_rental.thing_named(db, "the ladder or the drill") == (
        en.CHAT_RENT_WHICH.format(names="Ladder or Drill")
    )


WEDNESDAY_NOON = datetime(2026, 6, 10, 12, 17, tzinfo=UTC)


@pytest.mark.parametrize(
    "value", ["2026-13-01 10:00", "10:00", "", "friday", "friday 25:00", "someday 10:00"]
)
def test_read_time_wants_a_day_and_a_time(value):
    with pytest.raises(ValueError, match=r"write the day and the time|is not a day"):
        chat_rental.read_time(value, UTC, WEDNESDAY_NOON)


@pytest.mark.parametrize(
    ("start", "until", "expected"),
    [
        ("friday 18:00", "friday 20:00", ((12, 18), (12, 20))),
        ("Friday at 18:00", "sunday 20:00", ((12, 18), (14, 20))),
        ("tomorrow 10:00", "tomorrow 12:00", ((11, 10), (11, 12))),
        # The next Wednesday from now, and from the start: never one that is over.
        ("wednesday 14:00", "wednesday 16:00", ((10, 14), (10, 16))),
        ("wednesday 10:00", "wednesday 12:00", ((17, 10), (17, 12))),
        ("friday 22:00", "monday 08:00", ((12, 22), (15, 8))),
        ("monday next week 09:00", "tuesday next week 09:00", ((15, 9), (16, 9))),
        ("2026-06-20 09:00", "sunday 09:00", ((20, 9), (21, 9))),
        ("friday 18:00", "20:00", ((12, 18), (12, 20))),
        ("friday 22:00", "02:00", ((12, 22), (13, 2))),
    ],
)
def test_read_span_understands_the_members_days(start, until, expected):
    span = chat_rental.read_span(start, until, WEDNESDAY_NOON, UTC)
    assert ((span.starts_at.day, span.starts_at.hour), (span.ends_at.day, span.ends_at.hour)) == (
        expected
    )
