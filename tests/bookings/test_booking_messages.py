"""Booking messages: who is told what, when, and only once.

A request reaches everyone who may confirm, and once more if nobody answers; the
answer reaches the member, and the others on the board hear who gave it. A member's
change or cancellation reaches the board, and the board's reaches the member. Before
arriving the member hears where they sleep with the arrival checklist, the day
before leaving the leaving checklist, and once a week the COMMONS room hears who is
coming, with only what every member may see. Each message says how things are when
it goes out, or is dropped. In their own chat the board confirms and declines
requests by number; nobody else can.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import select
from tests.conftest import INTERNAL_TOKEN, SERVER, calls, says

from app.base import community, members
from app.base.models import ConfigKV
from app.bookings import bookings, checklists, messages, places, reminders
from app.bookings.bookings import Place, Stay
from app.bookings.models import Booking
from app.notifications.models import Notification
from app.notifications.outbox import DROP

NORA = f"@nora:{SERVER}"
BEA = f"@bea:{SERVER}"
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}


@pytest.fixture
def people(db, log_signer):
    """Nora is a member; Bea and Ole are on the board."""
    made = {
        "nora": members.add_member(db, NORA, "Nora", signer=log_signer),
        "bea": members.add_member(db, BEA, "Bea", ("board",), signer=log_signer),
        "ole": members.add_member(db, f"@ole:{SERVER}", "Ole", ("board",), signer=log_signer),
    }
    db.commit()
    return made


@pytest.fixture
def bed(db):
    school = places.create_space(db, places.SpaceSpec(name="School"))
    made = places.create_bed(db, school, places.BedSpec(name="Single", capacity=2))
    db.commit()
    return made


def today(db) -> date:
    return bookings.today(db)


def at(db, day: date, hour: int) -> datetime:
    return datetime.combine(day, time(hour), community.timezone(db)).astimezone(UTC)


def nora_asks(db, people, bed, first: int = 5, nights: int = 3, note: str = "") -> Booking:
    start = today(db) + timedelta(days=first)
    booking = bookings.book(
        db,
        people["nora"],
        Stay(start, start + timedelta(days=nights), (Place(1, bed=bed),), note or None),
    )
    db.commit()
    return booking


def sent(db, kind: str | None = None) -> list[tuple[str, str | None]]:
    """(kind, name) of each booking message queued, in order."""
    rows = db.scalars(select(Notification).order_by(Notification.id))
    return [
        (n.kind, n.user.display_name if n.user else None)
        for n in rows
        if n.kind.startswith("booking.") and (kind is None or n.kind == kind)
    ]


def facts(db, kind: str, name: str | None = None, now: datetime | None = None):
    """What the newest `kind` message (to `name`) says now, or DROP."""
    rows = db.scalars(
        select(Notification).where(Notification.kind == kind).order_by(Notification.id.desc())
    )
    n = next(r for r in rows if r.user is None or name is None or r.user.display_name == name)
    made = messages.MESSAGES[kind](db, n, now or datetime.now(UTC), community.timezone(db))
    return made if made is DROP else made["facts"]


# --- with a change ----------------------------------------------------------------


def test_a_request_reaches_everyone_who_may_confirm(db, people, bed):
    nora_asks(db, people, bed, note="With my dog")
    assert sent(db) == [(bookings.REQUESTED, "Bea"), (bookings.REQUESTED, "Ole")]
    said = facts(db, bookings.REQUESTED, "Bea")
    assert "Nora asks to stay from" in said
    assert "(3 nights), 1 person, sleeping in Single in School" in said
    assert "With my dog" in said


def test_a_stay_the_board_books_for_themselves_tells_nobody(db, people, bed):
    start = today(db) + timedelta(days=5)
    bookings.book(db, people["bea"], Stay(start, start + timedelta(days=2), (Place(1, bed=bed),)))
    db.commit()
    assert sent(db) == []


def test_a_stay_the_board_books_for_a_member_tells_the_member(db, people, bed):
    start = today(db) + timedelta(days=5)
    stay = Stay(start, start + timedelta(days=2), (Place(1, bed=bed),))
    booking = bookings.book(db, people["bea"], stay, member=people["nora"])
    db.commit()
    assert sent(db) == [(bookings.BOOKED_FOR, "Nora")]
    said = facts(db, bookings.BOOKED_FOR)
    assert said.startswith("Bea from the board booked a stay for them: from")
    assert "sleeping in Single in School" in said
    assert "It is confirmed" in said
    bookings.cancel(db, people["nora"], booking)
    assert facts(db, bookings.BOOKED_FOR) is DROP


def test_confirming_tells_the_member_and_the_others_on_the_board(db, people, bed):
    booking = nora_asks(db, people, bed)
    bookings.confirm(db, people["bea"], booking)
    db.commit()
    assert sent(db)[2:] == [(bookings.CONFIRMED, "Nora"), (bookings.ANSWERED, "Ole")]
    assert facts(db, bookings.CONFIRMED).startswith("Bea from the board confirmed their stay")
    assert facts(db, bookings.ANSWERED).startswith("Bea confirmed the stay Nora asked for")
    assert facts(db, bookings.REQUESTED, "Ole") is DROP  # answered before it went out


def test_declining_tells_the_member_why(db, people, bed):
    booking = nora_asks(db, people, bed)
    bookings.decline(db, people["ole"], booking, "We are painting the school.")
    db.commit()
    assert sent(db)[2:] == [(bookings.DECLINED, "Nora"), (bookings.ANSWERED, "Bea")]
    said = facts(db, bookings.DECLINED)
    assert "Ole from the board declined" in said
    assert "We are painting the school." in said
    assert "because: We are painting the school." in facts(db, bookings.ANSWERED)


def test_a_change_that_needs_confirming_again_is_a_request_again(db, people, bed):
    booking = nora_asks(db, people, bed)
    bookings.confirm(db, people["bea"], booking)
    db.commit()
    start = booking.arrives_on + timedelta(days=1)
    bookings.change(
        db, people["nora"], booking, Stay(start, booking.leaves_on, (Place(1, bed=bed),))
    )
    db.commit()
    assert sent(db)[-2:] == [(bookings.REQUESTED, "Bea"), (bookings.REQUESTED, "Ole")]
    said = facts(db, bookings.REQUESTED, "Bea")
    assert "Nora changed their stay; it waits again" in said
    assert "(3 nights)" in said
    assert "(2 nights)" in said


def test_a_change_without_confirming_and_a_cancel_reach_the_board(db, people, bed):
    booking = nora_asks(db, people, bed)
    bookings.confirm(db, people["bea"], booking)
    db.commit()
    end = booking.leaves_on - timedelta(days=1)
    bookings.change(
        db, people["nora"], booking, Stay(booking.arrives_on, end, (Place(1, bed=bed),))
    )
    db.commit()
    assert sent(db, bookings.CHANGED) == [(bookings.CHANGED, "Bea"), (bookings.CHANGED, "Ole")]
    assert "(2 nights)" in facts(db, bookings.CHANGED, "Bea")
    bookings.cancel(db, people["nora"], booking)
    db.commit()
    assert sent(db, bookings.CANCELLED) == [
        (bookings.CANCELLED, "Bea"), (bookings.CANCELLED, "Ole")
    ]  # fmt: skip
    assert facts(db, bookings.CANCELLED, "Bea").startswith("Nora cancelled their stay from")
    assert facts(db, bookings.CHANGED, "Bea") is DROP


# --- with time ----------------------------------------------------------------------


def test_a_request_nobody_answered_is_raised_once_more(db, people, bed):
    booking = nora_asks(db, people, bed)
    asked = booking.created_at
    assert reminders.queue_due(db, asked + timedelta(days=1)) == 0
    assert reminders.queue_due(db, asked + timedelta(days=2)) == 2
    assert reminders.queue_due(db, asked + timedelta(days=3)) == 0
    assert "asked 2 days ago" in facts(db, bookings.STILL_WAITING, "Bea", asked + timedelta(days=2))
    bookings.confirm(db, people["bea"], booking)
    assert facts(db, bookings.STILL_WAITING, "Ole") is DROP


def test_two_days_ahead_the_member_hears_where_they_sleep_and_what_to_do(db, people, bed):
    # Without the weekly post, which would count on a Monday.
    off = bookings.BookingSettings(weekly_post_on=None)
    db.add(ConfigKV(key=bookings.SETTINGS_KEY, value_json=off.model_dump()))
    key = checklists.PointSpec(checklist="arriving", text="Take the key from the box.", only="")
    checklists.create(db, key)
    booking = nora_asks(db, people, bed, first=5)
    bookings.confirm(db, people["bea"], booking)
    db.commit()
    soon = booking.arrives_on - timedelta(days=3)
    assert reminders.queue_due(db, at(db, soon, 9)) == 0
    assert reminders.queue_due(db, at(db, soon + timedelta(days=1), 9)) == 1
    assert reminders.queue_due(db, at(db, soon + timedelta(days=2), 9)) == 0
    said = facts(db, bookings.SOON, now=at(db, soon + timedelta(days=1), 9))
    assert said.startswith("Their stay begins in 2 days")
    assert "sleeping in Single in School" in said
    assert "1. Take the key from the box." in said


def test_no_reminder_for_a_request_or_a_cancelled_stay(db, people, bed):
    booking = nora_asks(db, people, bed, first=2)
    assert reminders.queue_due(db, at(db, today(db), 9)) == 0  # a request
    bookings.confirm(db, people["bea"], booking)
    db.commit()
    assert reminders.queue_due(db, at(db, today(db), 9)) == 1
    bookings.cancel(db, people["nora"], booking)
    assert facts(db, bookings.SOON) is DROP


def test_the_day_before_leaving_comes_the_leaving_checklist(db, people, bed):
    checklists.create(db, checklists.PointSpec(checklist="leaving", text="Strip the bed.", only=""))
    start = today(db)
    booking = bookings.book(
        db, people["bea"], Stay(start, start + timedelta(days=3), (Place(1, bed=bed),))
    )
    db.commit()
    assert reminders.queue_due(db, at(db, start + timedelta(days=1), 9)) == 0
    assert reminders.queue_due(db, at(db, start + timedelta(days=2), 9)) == 1
    said = facts(db, bookings.LEAVING)
    assert f"They leave tomorrow, {booking.leaves_on:%A %-d %B}" in said
    assert "1. Strip the bed." in said
    booking.left_at = at(db, start + timedelta(days=2), 10)  # left a day early
    assert facts(db, bookings.LEAVING) is DROP


def next_monday(db) -> date:
    d0 = today(db)
    return d0 + timedelta(days=7 - d0.weekday())


def test_once_a_week_the_room_hears_who_is_coming(db, people, bed):
    monday = next_monday(db)
    start = monday + timedelta(days=2)
    stay = Stay(start, start + timedelta(days=2), (Place(1, bed=bed),), "Bringing cake")
    bookings.confirm(db, people["bea"], bookings.book(db, people["nora"], stay))
    db.commit()
    reminders.queue_due(db, at(db, monday - timedelta(days=1), 9))
    assert sent(db, reminders.WEEK) == []
    reminders.queue_due(db, at(db, monday, 9))
    reminders.queue_due(db, at(db, monday, 15))
    post = db.scalars(select(Notification).where(Notification.kind == reminders.WEEK)).one()
    assert post.user_id is None
    said = post.details["facts"]
    assert "Nora, 1 person" in said
    assert "Single" not in said  # where she sleeps is hers and the board's
    assert "Bringing cake" not in said


def test_the_weekly_post_leaves_out_requests(db, people, bed):
    monday = next_monday(db)
    nora_asks(db, people, bed, first=(monday - today(db)).days + 1)
    reminders.queue_due(db, at(db, monday, 9))
    post = db.scalars(select(Notification).where(Notification.kind == reminders.WEEK)).one()
    assert "nobody has a confirmed stay" in post.details["facts"]


def test_the_weekly_post_can_be_switched_off(db, people, bed):
    off = bookings.BookingSettings(weekly_post_on=None)
    db.add(ConfigKV(key=bookings.SETTINGS_KEY, value_json=off.model_dump()))
    for day in range(7):
        reminders.queue_due(db, at(db, today(db) + timedelta(days=day), 9))
    assert sent(db, reminders.WEEK) == []


# --- the board in chat -----------------------------------------------------------------


def chat(client, fake_model, sender: str, tool: str, **args) -> tuple[str, list[str]]:
    fake_model.steps.clear()
    fake_model.tools.clear()
    fake_model.take(calls(tool, **args), says("Done."))
    r = client.post(
        "/internal/assistant",
        json={"sender": sender, "room_id": f"!dm:{SERVER}", "text": "…", "direct": True},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    return fake_model.tool_results()[-1], fake_model.tools[-1]


def test_the_board_confirms_and_declines_in_chat(client, db, people, bed, fake_model):
    one = nora_asks(db, people, bed, first=3)
    two = nora_asks(db, people, bed, first=10)
    said, _ = chat(client, fake_model, BEA, "requests_waiting")
    assert f"#{one.id}: Nora, from" in said
    assert f"#{two.id}: Nora, from" in said
    said, _ = chat(client, fake_model, BEA, "confirm_request", booking=f"#{one.id}")
    assert said.startswith("Confirmed: Nora, from")
    said, _ = chat(
        client, fake_model, BEA, "decline_request", booking=f"#{two.id}", reason="Full house."
    )
    assert said.startswith("Declined: Nora, from")
    db.expire_all()
    assert db.get(Booking, one.id).is_confirmed
    assert db.get(Booking, two.id).decline_reason == "Full house."
    said, _ = chat(client, fake_model, BEA, "confirm_request", booking=f"#{two.id}")
    assert said.startswith("Which request?")


def test_a_member_has_no_board_tools(client, db, people, bed, fake_model):
    booking = nora_asks(db, people, bed, first=3)
    _, names = chat(client, fake_model, NORA, "confirm_request", booking=f"#{booking.id}")
    assert "confirm_request" not in names
    db.expire_all()
    assert not db.get(Booking, booking.id).is_confirmed


def test_the_member_hears_when_the_board_changes_their_stay(db, people, bed):
    booking = nora_asks(db, people, bed, note="late arrival")
    bookings.confirm(db, people["bea"], booking)
    db.commit()
    end = booking.leaves_on - timedelta(days=1)
    bookings.change(
        db, people["bea"], booking, Stay(booking.arrives_on, end, (Place(1, bed=bed),), "")
    )
    db.commit()
    assert sent(db, bookings.YOURS_CHANGED) == [(bookings.YOURS_CHANGED, "Nora")]
    said = facts(db, bookings.YOURS_CHANGED, "Nora")
    assert said.startswith("Bea changed their stay.")
    assert "(3 nights)" in said
    assert "(2 nights)" in said
    assert "late arrival" in said


def test_the_member_hears_when_the_board_cancels_their_stay(db, people, bed):
    booking = nora_asks(db, people, bed)
    bookings.cancel(db, people["bea"], booking)
    db.commit()
    assert sent(db, bookings.YOURS_CANCELLED) == [(bookings.YOURS_CANCELLED, "Nora")]
    assert "Bea cancelled their stay" in facts(db, bookings.YOURS_CANCELLED, "Nora")


def test_nobody_hears_of_their_own_change_or_cancel(db, people, bed):
    booking = nora_asks(db, people, bed)
    end = booking.leaves_on - timedelta(days=1)
    bookings.change(
        db, people["nora"], booking, Stay(booking.arrives_on, end, (Place(1, bed=bed),))
    )
    bookings.cancel(db, people["nora"], booking)
    db.commit()
    assert sent(db, bookings.YOURS_CHANGED) == []
    assert sent(db, bookings.YOURS_CANCELLED) == []


def test_a_change_to_a_stay_cancelled_meanwhile_says_nothing(db, people, bed):
    booking = nora_asks(db, people, bed)
    end = booking.leaves_on - timedelta(days=1)
    bookings.change(db, people["bea"], booking, Stay(booking.arrives_on, end, (Place(1, bed=bed),)))
    bookings.cancel(db, people["bea"], booking)
    db.commit()
    assert facts(db, bookings.YOURS_CHANGED, "Nora") is DROP
