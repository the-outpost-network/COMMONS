"""Rentals of rentable things: overlaps, the end at the end time, the rental length,
changes, giving back early, cancels, database guards, room lines."""

from __future__ import annotations

import threading
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from tests.conftest import SERVER

from app.base import community, events, members
from app.base import decision_log as dl
from app.base.models import ConfigKV, DecisionLog, User
from app.base.textfmt import DASH
from app.notifications.models import EventFeed
from app.rentals import rentables
from app.rentals import rentals as cal
from app.rentals.models import Rentable, Rental

NOW = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)
STOCKHOLM = ZoneInfo("Europe/Stockholm")
H = timedelta(hours=1)


@pytest.fixture
def things(db):
    """The DRAFT Outpost set: the theatre, the car and the saw."""
    for name, type_, where in (
        ("Theatre", "space", None),
        ("Car", "vehicle", "the barn"),
        ("Saw", "tool", None),
    ):
        rentables.create(db, rentables.ThingSpec(name=name, type=type_, location=where))
    db.commit()
    return {t.slug: t for t in rentables.list_active(db)}


@pytest.fixture
def ana(db):
    m = members.add_member(db, f"@ana:{SERVER}", "Ana")
    db.commit()
    return m


@pytest.fixture
def bob(db):
    m = members.add_member(db, f"@bob:{SERVER}", "Bob")
    db.commit()
    return m


@pytest.fixture
def ada(db, log_signer):
    m = members.add_member(db, f"@ada:{SERVER}", "Ada", ("admin",), signer=log_signer)
    db.commit()
    return m


@pytest.fixture
def heard():
    got: list[events.Event] = []
    stop = events.subscribe(got.append)
    yield got
    stop()


def rent(db, member, thing, start_h, end_h=None, **kw):
    """Rent `thing` from NOW + start_h hours to NOW + end_h hours (None: no end)."""
    return cal.rent(
        db,
        member,
        thing,
        NOW + start_h * H,
        None if end_h is None else NOW + end_h * H,
        channel=kw.pop("channel", "matrix"),
        now=kw.pop("now", NOW),
        **kw,
    )


# --- overlaps ------------------------------------------------------------------


def test_overlapping_rental_rejected_with_what_is_in_the_way(db, things, ana, bob):
    theatre = things["theatre"]
    first = rent(db, ana, theatre, 24, 48)
    db.commit()
    with pytest.raises(cal.Conflict, match="Theatre is already rented") as e:
        rent(db, bob, theatre, 36, 60)
    assert [b.id for b in e.value.blocking] == [first.id]
    db.rollback()
    assert len(db.scalars(select(Rental)).all()) == 1


def test_back_to_back_rentals_do_not_clash(db, things, ana, bob):
    rent(db, ana, things["theatre"], 24, 48)
    rent(db, bob, things["theatre"], 48, 50)
    rent(db, bob, things["theatre"], 20, 24)
    db.commit()


def test_other_things_are_independent(db, things, ana, bob):
    rent(db, ana, things["theatre"], 24, 48)
    rent(db, bob, things["saw"], 24, 48)
    db.commit()


def test_whole_day_theatre_rental_from_chat_dates(db, things, ana, bob):
    """Two members rent the theatre for overlapping days; one gets it."""
    start, end = cal.day_range(date(2026, 12, 1), date(2026, 12, 13), STOCKHOLM)
    cal.rent(db, ana, things["theatre"], start, end, channel="matrix", now=NOW)
    db.commit()
    start2, end2 = cal.day_range(date(2026, 12, 13), date(2026, 12, 14), STOCKHOLM)
    with pytest.raises(cal.Conflict):
        cal.rent(db, bob, things["theatre"], start2, end2, channel="web", now=NOW)
    db.rollback()
    start3, end3 = cal.day_range(date(2026, 12, 14), date(2026, 12, 14), STOCKHOLM)
    cal.rent(db, bob, things["theatre"], start3, end3, channel="web", now=NOW)
    db.commit()


def test_concurrent_overlapping_rentals_one_wins(app, things, ana, bob):
    """Two sessions rent at the same moment; the database lets exactly one through."""
    flushed = threading.Event()
    results: dict[str, object] = {}
    theatre_id = things["theatre"].id

    def first():
        with app.state.sessionmaker() as s:
            cal.rent(
                s, s.get(User, ana.id), s.get(Rentable, theatre_id), NOW + 24 * H,
                NOW + 48 * H, channel="web", now=NOW,
            )  # fmt: skip
            flushed.set()  # row written, not committed: the second insert must wait
            threading.Event().wait(0.5)
            s.commit()
            results["first"] = "booked"

    def second():
        flushed.wait(5)
        with app.state.sessionmaker() as s:
            try:
                cal.rent(
                    s, s.get(User, bob.id), s.get(Rentable, theatre_id), NOW + 30 * H,
                    NOW + 40 * H, channel="matrix", now=NOW,
                )  # fmt: skip
                s.commit()
                results["second"] = "booked"
            except cal.Conflict as e:
                results["second"] = ("conflict", [b.user_id for b in e.blocking])

    threads = [threading.Thread(target=first), threading.Thread(target=second)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert results == {"first": "booked", "second": ("conflict", [ana.id])}


def test_cancelled_rental_frees_the_time(db, things, ana, bob):
    b = rent(db, ana, things["theatre"], 24, 48)
    cal.cancel(db, ana, b, now=NOW)
    rent(db, bob, things["theatre"], 24, 48)
    db.commit()


def test_failed_rental_keeps_earlier_events_of_the_transaction(db, things, ana, bob, heard):
    rent(db, ana, things["theatre"], 24, 48)
    with pytest.raises(cal.Conflict):
        rent(db, bob, things["theatre"], 30, 40)
    db.commit()
    assert [e.kind for e in heard] == ["rental.created"]


def test_rental_rolled_back_announces_nothing(db, things, ana, heard):
    rent(db, ana, things["theatre"], 24, 48)  # its savepoint is released, not committed
    assert heard == []
    db.rollback()
    db.commit()
    assert heard == []


# --- every rental ends at its end time --------------------------------------------


def test_without_an_end_a_rental_lasts_two_hours(db, things, ana, bob):
    saw = things["saw"]
    ana_saw = rent(db, ana, saw, 0)
    db.commit()
    assert (ana_saw.ends_at, ana_saw.blocks_until) == (NOW + 2 * H, NOW + 2 * H)
    with pytest.raises(cal.Conflict, match="Saw is already rented then"):
        rent(db, bob, saw, 1, 3)
    db.rollback()
    rent(db, bob, saw, 2, 3)
    db.commit()


def test_the_rental_length_is_a_community_setting(db, things, ana, bob):
    db.add(ConfigKV(key=rentables.SETTINGS_KEY, value_json={"open_rental_hours": 4}))
    db.commit()
    assert rent(db, ana, things["saw"], 0).ends_at == NOW + 4 * H
    with pytest.raises(cal.Conflict):
        rent(db, bob, things["saw"], 3, 5)
    db.rollback()
    rent(db, bob, things["saw"], 4, 5)


def test_a_rental_with_an_end_blocks_exactly_until_it(db, things, ana, bob):
    rent(db, ana, things["car"], 0, 2, destination="town")
    rent(db, bob, things["car"], 2, 4)
    db.commit()


@pytest.mark.parametrize("thing", ["theatre", "car", "saw"])
@pytest.mark.parametrize("end_h", [2, None])
def test_nobody_has_it_one_minute_after_its_end(db, things, ana, thing, end_h):
    """Nobody gave it back: it is gone from what is out, like a space."""
    b = rent(db, ana, things[thing], 0, end_h)
    db.commit()
    assert cal.who_has(db, things[thing], NOW + 2 * H - timedelta(minutes=1)) == [b]
    assert cal.who_has(db, things[thing], NOW + 2 * H + timedelta(minutes=1)) == []


def test_an_old_rental_without_an_end_ends_after_the_rental_length(db, things, ana):
    """Rentals made before every rental had an end, never given back."""
    db.execute(
        text(
            "INSERT INTO rental (rentable_id, user_id, starts_at, blocks_until, channel, "
            "created_at) VALUES (:t, :u, :s, :b, 'matrix', :s)"
        ),
        {"t": things["saw"].id, "u": ana.id, "s": NOW - 72 * H, "b": NOW - 70 * H},
    )
    db.commit()
    assert cal.who_has(db, things["saw"], NOW) == []
    assert cal.last_holder(db, things["saw"], NOW).member.id == ana.id


def test_who_had_it_last(db, things, ana, bob):
    saw = things["saw"]
    assert cal.last_holder(db, saw, NOW) is None
    rent(db, ana, saw, 0, 1)
    cal.cancel(db, bob, rent(db, bob, saw, 2, 3), now=NOW)
    db.commit()
    assert cal.last_holder(db, saw, NOW + 30 * timedelta(minutes=1)) is None  # Ana has it now
    assert cal.last_holder(db, saw, NOW + 4 * H).member.id == ana.id  # Bob cancelled
    early = rent(db, bob, saw, 5, 7)
    cal.return_item(db, bob, early, now=NOW + 6 * H)
    db.commit()
    assert cal.last_holder(db, saw, NOW + 8 * H).member.id == bob.id


# --- giving back early -----------------------------------------------------------


def test_giving_back_early_frees_the_thing_at_once(db, things, ana, bob, heard):
    saw = things["saw"]
    b = rent(db, ana, saw, 0)
    cal.return_item(db, ana, b, now=NOW + timedelta(minutes=30))
    assert (b.ends_at, b.returned_at, b.blocks_until) == (
        NOW + 2 * H,
        NOW + timedelta(minutes=30),
        NOW + timedelta(minutes=30),
    )
    assert cal.who_has(db, saw, NOW + H) == []
    rent(db, bob, saw, 1, 2)
    db.commit()
    assert heard[-2].kind == "rental.returned"
    assert "late" not in heard[-2].data


def test_who_may_give_back(db, things, ana, bob, ada):
    future = rent(db, ana, things["saw"], 5, 6)
    with pytest.raises(cal.RentalError, match="hasn't started"):
        cal.return_item(db, ana, future, now=NOW)
    now_b = rent(db, ana, things["car"], 0, 2)
    with pytest.raises(cal.NotAllowed):
        cal.return_item(db, bob, now_b, now=NOW + H)
    with pytest.raises(cal.NotAllowed):
        cal.return_item(db, ada, now_b, now=NOW + H)  # an admin neither: it is Ana's
    with pytest.raises(cal.RentalError, match="already ended"):
        cal.return_item(db, ana, now_b, now=NOW + 2 * H)
    cal.return_item(db, ana, now_b, now=NOW + H)
    with pytest.raises(cal.RentalError, match="already given back"):
        cal.return_item(db, ana, now_b, now=NOW + H)


def test_who_may_extend(db, things, ana, bob, ada, log_signer):
    b = rent(db, ana, things["car"], 0, 2)
    db.commit()
    with pytest.raises(cal.NotAllowed):
        cal.change(db, bob, b, ends_at=NOW + 3 * H, now=NOW + H)
    cal.change(db, ana, b, ends_at=NOW + 3 * H, now=NOW + H)
    cal.change(db, ada, b, ends_at=NOW + 4 * H, signer=log_signer, now=NOW + H)
    db.commit()
    assert b.blocks_until == NOW + 4 * H
    # Once it has ended, nobody extends it: it is rented again instead.
    for who, signer in ((ana, None), (ada, log_signer)):
        with pytest.raises(cal.RentalError, match="already ended"):
            cal.change(db, who, b, ends_at=NOW + 6 * H, signer=signer, now=NOW + 4 * H)


# --- what a rental asks ------------------------------------------------------------


def test_only_vehicles_say_where_to(db, things, ana):
    car = rent(db, ana, things["car"], 0, 2, destination="  to town  for shopping ")
    assert car.destination == "to town for shopping"
    with pytest.raises(cal.RentalError, match="only a vehicle"):
        rent(db, ana, things["saw"], 0, 2, destination="town")


def test_note_is_one_line_and_short(db, things, ana):
    assert rent(db, ana, things["saw"], 0, 1, note=" cutting   firewood ").note == (
        "cutting firewood"
    )
    with pytest.raises(cal.RentalError, match="one line"):
        rent(db, ana, things["saw"], 2, 3, note="a\x00b")
    with pytest.raises(cal.RentalError, match="at most 200"):
        rent(db, ana, things["saw"], 2, 3, note="x" * 201)


@pytest.mark.parametrize(
    ("start_h", "end_h", "message"),
    [
        (2, 1, "after the start"),
        (-3, -1, "start is already over"),
        (-0.1, None, None),  # "now" a few minutes ago is fine
    ],
)
def test_times(db, things, ana, start_h, end_h, message):
    if message is None:
        rent(db, ana, things["saw"], start_h, end_h)
        return
    with pytest.raises(cal.RentalError, match=message):
        rent(db, ana, things["saw"], start_h, end_h)


def test_too_far_ahead_and_naive_times_rejected(db, things, ana):
    with pytest.raises(cal.RentalError, match="two years"):
        rent(db, ana, things["theatre"], 24 * 800, 24 * 801)
    with pytest.raises(cal.RentalError, match="timezone"):
        cal.rent(
            db, ana, things["theatre"], datetime(2026, 12, 1, 10),  # noqa: DTZ001
            channel="web", now=NOW,
        )  # fmt: skip


def test_deactivated_member_and_archived_thing(db, things, ana, ada, log_signer):
    rentables.archive(db, things["theatre"])
    with pytest.raises(cal.RentalError, match="can't be rented"):
        rent(db, ana, things["theatre"], 1, 2)
    members.deactivate(db, ana, ada.id, signer=log_signer, channel="web")
    with pytest.raises(cal.NotAllowed):
        rent(db, ana, things["saw"], 1, 2)


# --- changing a rental ------------------------------------------------------------


def test_member_extends_shortens_and_removes_the_end(db, things, ana, bob, heard):
    saw = things["saw"]
    b = rent(db, ana, saw, 0, 2)
    rent(db, bob, saw, 4, 6)
    db.commit()
    cal.change(db, ana, b, ends_at=NOW + 4 * H, now=NOW + H)  # extend while free
    assert b.blocks_until == NOW + 4 * H
    with pytest.raises(cal.Conflict, match="already rented"):
        cal.change(db, ana, b, ends_at=NOW + 5 * H, now=NOW + H)
    db.refresh(b)
    assert b.ends_at == NOW + 4 * H  # the refused change left it as it was
    cal.change(db, ana, b, ends_at=NOW + 3 * H, note="almost done", now=NOW + H)
    db.commit()
    assert [e.kind for e in heard][-2:] == ["rental.changed", "rental.changed"]
    assert heard[-1].data["old"]["ends_at"] == (NOW + 4 * H).isoformat()


def test_removing_the_end_gives_the_rental_length_from_the_start(db, things, ana):
    b = rent(db, ana, things["saw"], 1, 5)
    cal.change(db, ana, b, ends_at=None, now=NOW)
    assert (b.ends_at, b.blocks_until) == (NOW + 3 * H, NOW + 3 * H)


def test_a_started_rental_keeps_its_start_and_no_change_is_quiet(db, things, ana, heard):
    b = rent(db, ana, things["theatre"], 0, 2)
    db.commit()
    with pytest.raises(cal.RentalError, match="start stays"):
        cal.change(db, ana, b, starts_at=NOW + H, now=NOW + timedelta(minutes=5))
    cal.change(db, ana, b, ends_at=NOW + 2 * H, now=NOW)
    db.commit()
    assert [e.kind for e in heard] == ["rental.created"]


def test_only_the_member_or_an_admin_changes_a_rental(db, things, ana, bob, ada, log_signer):
    b = rent(db, ana, things["car"], 1, 2)
    db.commit()
    with pytest.raises(cal.NotAllowed):
        cal.change(db, bob, b, ends_at=NOW + 3 * H, now=NOW)
    with pytest.raises(dl.DecisionLogError):
        cal.change(db, ada, b, ends_at=NOW + 3 * H, now=NOW)
    cal.change(
        db, ada, b, ends_at=NOW + 3 * H, destination="the station", signer=log_signer, now=NOW
    )
    db.commit()
    entry = db.scalars(
        select(DecisionLog).where(DecisionLog.kind == "rental.changed_by_admin")
    ).one()
    assert entry.actor_user_id == ada.id
    assert entry.payload_json["member_id"] == ana.id
    assert entry.payload_json["old"]["ends_at"] == (NOW + 2 * H).isoformat()
    assert entry.payload_json["new"]["destination"] == "the station"
    assert b.updated_by == ada.id
    assert dl.verify_db(db).ok


def test_given_back_or_cancelled_rentals_cant_change(db, things, ana):
    b = rent(db, ana, things["saw"], 2, 3)
    cal.cancel(db, ana, b, now=NOW)
    with pytest.raises(cal.RentalError, match="cancelled"):
        cal.change(db, ana, b, note="x", now=NOW)


# --- cancelling ----------------------------------------------------------------------


def test_cancel_rules(db, things, ana, bob):
    b = rent(db, ana, things["theatre"], 24, 48)
    with pytest.raises(cal.NotAllowed):
        cal.cancel(db, bob, b, now=NOW)
    started = rent(db, ana, things["saw"], 0, 2)
    with pytest.raises(cal.RentalError, match="already started"):
        cal.cancel(db, ana, started, now=NOW + H)


def test_admin_cancel_is_logged_with_reason(db, things, ana, ada, log_signer, heard):
    b = rent(db, ana, things["theatre"], 24, 48)
    db.commit()
    cal.admin_cancel(db, ada, b, "  double booked by mistake ", log_signer, now=NOW)
    db.commit()
    entry = db.scalars(
        select(DecisionLog).where(DecisionLog.kind == "rental.cancelled_by_admin")
    ).one()
    assert entry.actor_user_id == ada.id
    assert entry.payload_json["reason"] == "double booked by mistake"
    assert entry.payload_json["rentable"] == "theatre"
    assert heard[-1].data["by_admin"] is True
    assert dl.verify_db(db).ok


def test_admin_cancel_needs_admin_and_reason(db, things, ana, bob, ada, log_signer):
    b = rent(db, ana, things["theatre"], 24, 48)
    with pytest.raises(cal.NotAllowed):
        cal.admin_cancel(db, bob, b, "mine now", log_signer, now=NOW)
    with pytest.raises(cal.RentalError, match="reason"):
        cal.admin_cancel(db, ada, b, "   ", log_signer, now=NOW)


# --- database guards -----------------------------------------------------------------


def test_rentals_are_never_deleted_and_who_rented_what_stays(db, things, ana, bob):
    b = rent(db, ana, things["theatre"], 24, 48)
    db.commit()
    for sql, match in [
        ("DELETE FROM rental", "never deleted"),
        ("TRUNCATE rental CASCADE", "never deleted"),
        ("UPDATE rental SET user_id = :bob", "can't change"),
        ("UPDATE rental SET rentable_id = :saw", "can't change"),
    ]:
        with pytest.raises(DBAPIError, match=match):
            db.execute(text(sql), {"bob": bob.id, "saw": things["saw"].id})
        db.rollback()
    later = (
        "UPDATE rental SET ends_at = ends_at + interval '1 hour', "
        "blocks_until = blocks_until + interval '1 hour'"
    )
    db.execute(text(later))  # an end can move later now, while the time is free
    db.commit()
    db.execute(text("UPDATE rental SET cancelled_at = now(), cancelled_by = user_id"))
    db.commit()
    for sql in ("UPDATE rental SET cancel_reason = 'rewritten'", later):
        with pytest.raises(DBAPIError, match="already cancelled"):
            db.execute(text(sql))
        db.rollback()
    assert db.get(Rental, b.id) is not None


def test_a_given_back_rental_keeps_its_times(db, things, ana):
    rent(db, ana, things["saw"], 0, 2)
    b = db.scalars(select(Rental)).one()
    cal.return_item(db, ana, b, now=NOW + H)
    db.commit()
    with pytest.raises(DBAPIError, match="already given back"):
        db.execute(text("UPDATE rental SET returned_at = NULL"))
    db.rollback()


def test_database_checks_the_blocking_end(db, things, ana):
    insert = text(
        "INSERT INTO rental (rentable_id, user_id, starts_at, ends_at, blocks_until, channel, "
        "created_at) VALUES (:b, :m, :s, :e, :u, 'web', now())"
    )
    for ends, until in [(NOW + H, NOW + 2 * H), (None, NOW), (NOW - H, NOW - H)]:
        with pytest.raises(IntegrityError):
            db.execute(
                insert, {"b": things["saw"].id, "m": ana.id, "s": NOW, "e": ends, "u": until}
            )
        db.rollback()


# --- reading -----------------------------------------------------------------------


def test_availability(db, things, ana):
    saw = things["saw"]
    b = rent(db, ana, saw, 2, 4)
    assert not cal.availability(db, saw, NOW + 3 * H, NOW + 5 * H).free
    free = cal.availability(db, saw, NOW + 4 * H, NOW + 6 * H)
    assert (free.free, free.rentals) == (True, [])
    assert not cal.availability(db, saw, NOW + 3 * H).free  # no end: the 2-hour window
    assert cal.next_rental(db, saw, NOW).id == b.id


def test_day_range_follows_the_local_calendar_across_dst():
    start, end = cal.day_range(date(2026, 10, 25), date(2026, 10, 25), STOCKHOLM)
    assert (start, end - start) == (datetime(2026, 10, 24, 22, 0, tzinfo=UTC), timedelta(hours=25))
    with pytest.raises(cal.RentalError):
        cal.day_range(date(2026, 12, 2), date(2026, 12, 1), STOCKHOLM)


# --- the COMMONS room ------------------------------------------------------------------


def feed_lines(db) -> list[str]:
    rows = db.scalars(select(EventFeed.summary).order_by(EventFeed.id))
    return [line.replace(DASH, "-") for line in rows]


def test_every_rental_and_change_gets_a_room_line(db, things, ana, bob, ada, log_signer):
    community.main_property(db).timezone = "Europe/Stockholm"
    db.commit()
    trip = rent(db, ana, things["car"], 1, 3, destination="town for shopping", note="bags")
    db.commit()
    cal.change(db, ana, trip, ends_at=NOW + 4 * H, now=NOW)
    db.commit()
    cal.change(db, ada, trip, ends_at=NOW + 5 * H, signer=log_signer, now=NOW)
    db.commit()
    saw = rent(db, bob, things["saw"], 0)
    db.commit()
    later = NOW + 5 * H
    cal.rent(db, ana, things["saw"], later, later + H, channel="web", now=later)
    db.commit()
    cal.return_item(db, bob, saw, now=NOW + H)
    db.commit()
    lines = feed_lines(db)
    assert lines[0] == (
        "Ana rented Car: Tue 10 Nov 2026, 14:00-16:00, going to town for shopping (bags)"
    )
    assert lines[1].startswith("Ana changed the rental of Car: now Tue 10 Nov 2026, 14:00-17:00")
    assert lines[2].startswith("Ada changed Ana's rental of Car: now")
    assert lines[3] == "Bob rented Saw: Tue 10 Nov 2026, 13:00-15:00"
    assert lines[4] == "Ana rented Saw: Tue 10 Nov 2026, 18:00-19:00"
    assert lines[5] == "Bob gave back Saw"


def test_web_time_names_nearby_days_and_keeps_the_year_when_it_differs():
    from app.base.textfmt import web_time

    tz = ZoneInfo("Europe/Stockholm")
    now = datetime(2026, 11, 14, 10, 0, tzinfo=UTC)  # Sat 14 Nov, 11:00 in Stockholm
    at = lambda *a: datetime(*a, tzinfo=tz)  # noqa: E731
    assert web_time(at(2026, 11, 14, 8, 27), tz, now) == "Today 08:27"
    assert web_time(at(2026, 11, 13, 19, 27), tz, now) == "Yesterday 19:27"
    assert web_time(at(2026, 11, 15, 10, 0), tz, now) == "Tomorrow 10:00"
    assert web_time(at(2026, 11, 10, 14, 0), tz, now) == "Tue 10 Nov 14:00"
    assert web_time(at(2025, 12, 31, 23, 0), tz, now) == "Wed 31 Dec 2025 23:00"
    # UTC in, local out: 23:30 UTC on the 13th is already the 14th in Stockholm.
    assert web_time(datetime(2026, 11, 13, 23, 30, tzinfo=UTC), tz, now) == "Today 00:30"
