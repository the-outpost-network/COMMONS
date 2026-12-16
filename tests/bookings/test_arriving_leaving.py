"""Arriving and leaving: COMMONS asks, the member answers, the real days count.

Writing down the day someone arrived or left, on the web, in chat and through the
service, and who may; that coming later and leaving earlier change the people per
night while coming earlier and staying longer are refused; and the questions in the
evening of the day of arriving and of leaving: when they are asked, only once, not
when the member already said so, and not for a request.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import select
from tests.conftest import INTERNAL_TOKEN, SERVER, calls, says, sign_in

from app.base import community, members
from app.base.models import ConfigKV
from app.bookings import arrivals, bookings, places
from app.bookings.bookings import Place, Stay
from app.bookings.models import Booking
from app.notifications.models import Notification
from app.notifications.outbox import DROP

NORA = f"@nora:{SERVER}"
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}


@pytest.fixture
def people(db, log_signer):
    """Nora and Tom are members, Bea is on the board."""
    made = {
        "nora": members.add_member(db, NORA, "Nora", signer=log_signer),
        "tom": members.add_member(db, f"@tom:{SERVER}", "Tom", signer=log_signer),
        "bea": members.add_member(db, f"@bea:{SERVER}", "Bea", ("board",), signer=log_signer),
    }
    db.commit()
    return made


@pytest.fixture
def bed(db):
    school = places.create_space(db, places.SpaceSpec(name="School"))
    made = places.create_bed(db, school, places.BedSpec(name="Single", capacity=1))
    db.commit()
    return made


def today(db) -> date:
    return bookings.today(db)


def at(db, day: date, hour: int, minute: int = 0) -> datetime:
    """`day` at that time on the property's clock."""
    return datetime.combine(day, time(hour, minute), community.timezone(db)).astimezone(UTC)


def nora_stays(db, people, bed, first: int = 0, nights: int = 3, *, confirmed=True) -> Booking:
    """Nora's stay in the single bed from `first` days from today, confirmed by Bea."""
    start = today(db) + timedelta(days=first)
    booking = bookings.book(
        db, people["nora"], Stay(start, start + timedelta(days=nights), (Place(1, bed=bed),))
    )
    if confirmed:
        bookings.confirm(db, people["bea"], booking)
    db.commit()
    return booking


def per_night(db, first: int, last: int) -> list[int]:
    d0 = today(db)
    return list(
        bookings.people_per_night(db, d0 + timedelta(days=first), d0 + timedelta(days=last))
        .values()
    )  # fmt: skip


# --- writing down the real days ------------------------------------------------------


def test_coming_a_day_later_frees_the_first_night(db, people, bed):
    booking = nora_stays(db, people, bed, first=0)
    assert per_night(db, 0, 2) == [1, 1, 1]
    tomorrow = today(db) + timedelta(days=1)
    bookings.arrive(db, people["nora"], booking, tomorrow, now=at(db, tomorrow, 18))
    db.commit()
    assert per_night(db, 0, 2) == [0, 1, 1]
    assert bookings.arrived_on(db, booking) == tomorrow


def test_leaving_a_day_early_frees_the_last_night(db, people, bed):
    booking = nora_stays(db, people, bed, first=0)
    second = today(db) + timedelta(days=2)
    bookings.leave(db, people["nora"], booking, second, now=at(db, second, 10))
    db.commit()
    assert per_night(db, 0, 2) == [1, 1, 0]


def test_arriving_earlier_or_staying_longer_is_a_change_of_the_stay(db, people, bed):
    booking = nora_stays(db, people, bed, first=1)
    with pytest.raises(bookings.BookingError, match="arriving earlier is a change"):
        bookings.arrive(db, people["nora"], booking, today(db))
    end = booking.leaves_on
    with pytest.raises(bookings.BookingError, match="staying longer is a change"):
        bookings.leave(db, people["nora"], booking, end + timedelta(days=1), now=at(db, end, 23))
    assert (booking.arrived_at, booking.left_at) == (None, None)


def test_days_that_havent_come_or_dont_fit_are_refused(db, people, bed):
    booking = nora_stays(db, people, bed, first=0)
    with pytest.raises(bookings.BookingError, match="hasn't come yet"):
        bookings.arrive(db, people["nora"], booking, today(db) + timedelta(days=1))
    last = booking.leaves_on
    with pytest.raises(bookings.BookingError, match="after the stay ended"):
        bookings.arrive(db, people["nora"], booking, last, now=at(db, last, 12))
    second = today(db) + timedelta(days=1)
    bookings.arrive(db, people["nora"], booking, second, now=at(db, second, 12))
    with pytest.raises(bookings.BookingError, match="at least one night"):
        bookings.leave(db, people["nora"], booking, second, now=at(db, second, 12))


def test_only_the_member_or_the_board_says_so(db, people, bed):
    booking = nora_stays(db, people, bed, first=0)
    with pytest.raises(bookings.NotAllowed):
        bookings.arrive(db, people["tom"], booking, today(db))
    bookings.arrive(db, people["bea"], booking, today(db))
    assert booking.arrived_at is not None
    bookings.cancel(db, people["nora"], booking)
    with pytest.raises(bookings.BookingError, match="cancelled"):
        bookings.leave(db, people["nora"], booking, today(db))


# --- COMMONS asks ----------------------------------------------------------------------


def questions(db) -> list[tuple[str, int]]:
    rows = db.scalars(select(Notification).order_by(Notification.id))
    return [(n.kind, n.user_id) for n in rows if n.kind in (arrivals.ARRIVED, arrivals.LEFT)]


def test_it_asks_in_the_evening_of_the_day_of_arriving_once(db, people, bed):
    nora_stays(db, people, bed, first=0)
    d0 = today(db)
    assert arrivals.queue_due(db, at(db, d0, 18, 59)) == 0
    assert arrivals.queue_due(db, at(db, d0, 19)) == 1
    assert arrivals.queue_due(db, at(db, d0, 21)) == 0
    assert arrivals.queue_due(db, at(db, d0 + timedelta(days=1), 9)) == 0
    assert questions(db) == [(arrivals.ARRIVED, people["nora"].id)]


def test_no_question_when_they_already_said_or_it_is_a_request(db, people, bed):
    booking = nora_stays(db, people, bed, first=0)
    bookings.arrive(db, people["nora"], booking, today(db))
    db.commit()
    asking = bookings.book(
        db, people["tom"],
        Stay(today(db), today(db) + timedelta(days=2), (Place(1, bed=bed_two(db)),)),
    )  # fmt: skip
    db.commit()
    assert not asking.is_confirmed
    assert arrivals.queue_due(db, at(db, today(db), 20)) == 0


def bed_two(db):
    school = places.create_space(db, places.SpaceSpec(name="Barn"))
    return places.create_bed(db, school, places.BedSpec(name="Cot", capacity=1))


def test_a_box_that_was_off_asks_the_next_day_but_not_later(db, people, bed):
    nora_stays(db, people, bed, first=0)
    d0 = today(db)
    assert arrivals.queue_due(db, at(db, d0 + timedelta(days=2), 9)) == 0
    assert arrivals.queue_due(db, at(db, d0 + timedelta(days=1), 9)) == 1


def test_it_asks_whether_they_left_on_the_day_of_leaving(db, people, bed):
    booking = nora_stays(db, people, bed, first=0, nights=1)
    end = booking.leaves_on
    assert arrivals.queue_due(db, at(db, end, 19, 30)) == 2  # never said they arrived
    assert questions(db) == [
        (arrivals.ARRIVED, people["nora"].id), (arrivals.LEFT, people["nora"].id)
    ]  # fmt: skip


@pytest.mark.quiet_hours
def test_a_question_due_in_the_quiet_hours_waits_for_the_morning(db, people, bed):
    late = bookings.BookingSettings(asks_at="23:00")
    db.add(ConfigKV(key=bookings.SETTINGS_KEY, value_json=late.model_dump()))
    nora_stays(db, people, bed, first=0)
    d0 = today(db)
    arrivals.queue_due(db, at(db, d0, 23, 5))
    n = db.scalars(select(Notification).where(Notification.kind == arrivals.ARRIVED)).one()
    assert n.send_at == at(db, d0 + timedelta(days=1), 8)


def test_the_question_says_the_stay_and_drops_once_answered(db, people, bed):
    booking = nora_stays(db, people, bed, first=0)
    arrivals.queue_due(db, at(db, today(db), 19))
    n = db.scalars(select(Notification).where(Notification.kind == arrivals.ARRIVED)).one()
    tz = community.timezone(db)
    facts = arrivals.arrived_message(db, n, at(db, today(db), 19), tz)["facts"]
    assert f"arriving {booking.arrives_on:%A %-d %B}" in facts
    assert "Single in School" in facts
    assert "haven't said whether they have arrived" in facts
    bookings.arrive(db, people["nora"], booking, today(db))
    assert arrivals.arrived_message(db, n, at(db, today(db), 19), tz) is DROP


# --- in chat and on the web -----------------------------------------------------------


def told(client, fake_model, tool: str, **args) -> str:
    fake_model.steps.clear()
    fake_model.take(calls(tool, **args), says("Done."))
    r = client.post(
        "/internal/assistant",
        json={"sender": NORA, "room_id": f"!dm:{SERVER}", "text": "…"},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    return fake_model.tool_results()[-1]


def test_the_answer_in_chat_is_written_down(client, db, people, bed, fake_model):
    booking = nora_stays(db, people, bed, first=0)
    said = told(client, fake_model, "arrived")
    assert said.startswith(f"Written down: arrived on {today(db):%A %-d %B}")
    db.expire_all()
    assert bookings.arrived_on(db, booking) == today(db)
    later = today(db) + timedelta(days=1)
    said = told(client, fake_model, "left_the_property", day=str(later))
    assert said == "Nothing done: that day hasn't come yet."
    said = told(client, fake_model, "arrived", day=str(today(db) - timedelta(days=1)))
    assert said.startswith("Nothing done: the stay begins on")


def test_in_chat_without_a_stay_now_nothing_is_written(client, db, people, bed, fake_model):
    nora_stays(db, people, bed, first=10)
    said = told(client, fake_model, "arrived")
    assert said == "You have no stay that begins or ends around today."


def test_one_tap_on_the_web(client, fake_matrix, db, people, bed):
    booking = nora_stays(db, people, bed, first=0)
    fake_matrix.user_id = NORA
    assert sign_in(client, fake_matrix).status_code == 303
    page = client.get("/bookings").text
    assert "I&#39;m here" in page
    token = re.search(r'name="csrf_token" value="([0-9a-f]+)"', page)[1]
    r = client.post(
        f"/bookings/{booking.id}/arrived", data={"csrf_token": token}, follow_redirects=False
    )
    assert r.headers["location"] == "/bookings?done=arrived"
    page = client.get("/bookings?done=arrived").text
    assert "Welcome! You&#39;re written down as here." in page
    assert f"Arrived {today(db):%a %-d %b}" in page
    assert "I&#39;m here" not in page
    assert "I&#39;ve left" in page
