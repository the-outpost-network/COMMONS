"""The board's planning: requests with Confirm and Decline, a week of nights with
every place, moving a booking (the member is told), booking for a member, and one
night at a time on a phone.

Who may open which page is in test_authz_matrix.py; the rules themselves are in
test_bookings.py.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from tests.conftest import SERVER, sign_in

from app.base import members
from app.bookings import bookings, messages, places, planning
from app.bookings.bookings import Place, Stay
from app.bookings.models import Booking
from app.notifications.models import Notification
from app.notifications.outbox import DROP

BEA = f"@bea:{SERVER}"


def day(n: int) -> date:
    return datetime.now(UTC).date() + timedelta(days=n)


@pytest.fixture
def site(db):
    """The school with a single and a double bed, a meadow with 3 camping spots and
    1 parking spot, and the bell tent, which takes 2 spots."""
    school = places.create_space(db, places.SpaceSpec(name="School"))
    meadow = places.create_space(
        db, places.SpaceSpec(name="Meadow", camping_spots=3, parking_spots=1)
    )
    made = {
        "school": school,
        "meadow": meadow,
        "single": places.create_bed(db, school, places.BedSpec(name="Single", capacity=1)),
        "double": places.create_bed(db, school, places.BedSpec(name="Double", capacity=2)),
        "bell": places.create_community_tent(
            db, places.TentSpec(name="Bell tent", capacity=4, spots_needed=2)
        ),
    }
    db.commit()
    return made


@pytest.fixture
def people(db, log_signer):
    made = {
        "nora": members.add_member(db, f"@nora:{SERVER}", "Nora", signer=log_signer),
        "tom": members.add_member(db, f"@tom:{SERVER}", "Tom", signer=log_signer),
    }
    db.commit()
    return made


def _signed_in(client, fake_matrix, db, log_signer, user_id, name, roles):
    client.member = members.add_member(db, user_id, name, roles, signer=log_signer)
    db.commit()
    fake_matrix.user_id = user_id
    assert sign_in(client, fake_matrix).status_code == 303
    client.token = re.search(r'name="csrf_token" value="([0-9a-f]+)"', client.get("/").text)[1]
    return client


@pytest.fixture
def board(client, fake_matrix, db, log_signer):
    """Bea from the board, signed in."""
    return _signed_in(client, fake_matrix, db, log_signer, BEA, "Bea", ("board",))


@pytest.fixture
def member(client, fake_matrix, db, log_signer):
    """Ida, a member, signed in."""
    return _signed_in(client, fake_matrix, db, log_signer, f"@ida:{SERVER}", "Ida", ())


def post(client, url: str, **data):
    return client.post(url, data={"csrf_token": client.token, **data}, follow_redirects=False)


def fresh(db, booking: Booking) -> Booking:
    db.expire_all()
    return db.get(Booking, booking.id)


def in_bed(bed, people=1):
    return (Place(people, bed=bed),)


# --- requests ------------------------------------------------------------------------


def test_requests_come_first_and_the_board_confirms_one(db, site, people, board):
    nora = bookings.book(
        db, people["nora"], Stay(day(3), day(5), in_bed(site["single"]), "by train")
    )
    db.commit()
    page = board.get("/planning").text
    assert page.index("Waiting for you") < page.index("Week of")
    assert "Nora" in page
    assert "by train" in page
    assert "Single in School" in page

    r = post(board, f"/planning/{nora.id}/confirm")
    assert (r.status_code, r.headers["location"]) == (303, "/planning?done=confirmed")
    assert fresh(db, nora).confirmed_by == board.member.id
    assert "No requests are waiting." in board.get("/planning?done=confirmed").text


def test_declining_needs_a_reason_the_member_then_reads(db, site, people, board):
    nora = bookings.book(db, people["nora"], Stay(day(3), day(5), in_bed(site["single"])))
    db.commit()
    r = post(board, f"/planning/{nora.id}/decline", reason="  ")
    assert r.status_code == 400
    assert "Please give a reason." in r.text
    assert fresh(db, nora).declined_at is None

    r = post(board, f"/planning/{nora.id}/decline", reason="The school is painted then")
    assert r.status_code == 303
    nora = fresh(db, nora)
    assert (nora.decline_reason, nora.holds_places) == ("The school is painted then", False)


def test_the_stays_page_links_the_board_to_planning_with_what_waits(db, site, people, board):
    bookings.book(db, people["nora"], Stay(day(3), day(5), in_bed(site["single"])))
    db.commit()
    page = board.get("/bookings").text
    assert 'href="/planning"' in page
    assert "1 waiting" in page


def test_a_member_sees_no_planning_and_books_only_for_themselves(db, site, people, member):
    assert 'href="/planning"' not in member.get("/bookings").text
    nora = people["nora"]
    r = member.get(f"/bookings/new?member={nora.id}&arrives={day(3)}&leaves={day(5)}&people=1")
    assert r.status_code == 403
    r = post(member, "/bookings", member=str(nora.id), arrives=day(3).isoformat(),
             leaves=day(5).isoformat(), people="1", place=f"bed:{site['single'].id}")  # fmt: skip
    assert r.status_code == 403
    assert db.scalars(select(Booking)).all() == []


# --- the week ------------------------------------------------------------------------


def test_the_week_shows_who_sleeps_where_and_how_many_each_night(db, site, people, bea):
    nora, tom = people["nora"], people["tom"]
    first = bookings.book(db, nora, Stay(day(1), day(3), in_bed(site["double"], 2)))
    bookings.confirm(db, bea, first)
    bookings.book(
        db, tom, Stay(day(2), day(4), (Place(3, space=site["meadow"], tent=site["bell"]),))
    )
    db.commit()

    plan = planning.plan(db, day(0), 7)
    assert [(n.confirmed, n.requested) for n in plan.nights[:5]] == [
        (0, 0), (2, 0), (2, 3), (0, 3), (0, 0),
    ]  # fmt: skip
    school, tents, meadow = plan.groups
    assert (school.title, [r.label for r in school.rows]) == ("School", ["Double", "Single"])
    double = school.rows[0]
    assert [s.name for s in double.cells[day(1)]] == ["Nora"]
    assert double.cells[day(1)][0].requested is False
    assert day(3) not in double.cells  # Nora leaves that day: free for the night
    bell = tents.rows[0].cells[day(2)][0]
    assert (bell.name, bell.people, bell.requested, bell.where) == ("Tom", 3, True, "Meadow")
    camping, parking = meadow.rows
    assert (camping.used[day(2)], camping.spots, parking.used[day(2)]) == (2, 3, 0)


@pytest.fixture
def bea(db, log_signer):
    """Bea from the board, not signed in."""
    made = members.add_member(db, BEA, "Bea", ("board",), signer=log_signer)
    db.commit()
    return made


def test_tents_and_vans_members_bring_show_under_the_space_they_need(db, site, people):
    nora = people["nora"]
    tent = places.add_own(db, nora, places.OwnSpec(kind="tent", name="Green tent", capacity=2))
    van = places.add_own(db, people["tom"], places.OwnSpec(kind="van", name="Bus", capacity=2))
    bookings.book(db, nora, Stay(day(1), day(2), (Place(2, space=site["meadow"], tent=tent),)))
    bookings.book(
        db, people["tom"], Stay(day(1), day(2), (Place(1, space=site["meadow"], van=van),))
    )
    db.commit()

    meadow = planning.plan(db, day(0), 3).groups[-1]
    assert [(r.label, r.detail) for r in meadow.rows] == [
        ("Camping spots used", ""),
        ("Parking spots used", ""),
        ("Green tent", "their own tent, needs a camping spot"),
        ("Bus", "their own van, needs a parking spot"),
    ]
    assert meadow.rows[0].used[day(1)] == 1
    assert meadow.rows[1].used[day(1)] == 1
    assert [s.name for s in meadow.rows[2].cells[day(1)]] == ["Nora"]


def test_the_page_shows_a_week_and_on_a_phone_one_night(db, site, people, board):
    bookings.book(db, people["nora"], Stay(day(3), day(5), in_bed(site["single"])))
    db.commit()
    page = board.get(f"/planning?start={day(3).isoformat()}").text
    assert 'class="table-wrap plan-grid"' in page
    assert 'class="plan-day"' in page
    assert f"Night of {day(3):%A %-d %B}" in page
    assert f'href="/planning?start={day(4).isoformat()}"' in page  # the next night
    assert f'href="/planning?start={day(10).isoformat()}"' in page  # the next week
    assert 'class="stayer asking"' in page  # Nora's request, marked as one
    assert board.get("/planning?start=nonsense").status_code == 200


# --- moving --------------------------------------------------------------------------


def test_the_board_moves_a_booking_and_the_member_is_told(db, site, people, board):
    nora = bookings.book(db, people["nora"], Stay(day(3), day(5), in_bed(site["single"])))
    bookings.confirm(db, board.member, nora)
    db.commit()
    page = board.get(f"/planning/{nora.id}").text
    assert "Move to another place" in page
    assert f'value="bed:{site["double"].id}"' in page
    assert f'value="bed:{site["single"].id}"' not in page  # where she is already

    r = post(board, f"/planning/{nora.id}/move", place=f"bed:{site['double'].id}")
    assert (r.status_code, r.headers["location"]) == (303, "/planning?done=moved")
    nora = fresh(db, nora)
    assert [p.bed_id for p in nora.places] == [site["double"].id]
    assert nora.confirmed_at is not None  # the board chose it: still confirmed

    (told,) = db.scalars(select(Notification).where(Notification.kind == bookings.MOVED))
    assert (told.user_id, told.subject_id) == (people["nora"].id, nora.id)
    facts = messages.moved(db, told, datetime.now(UTC), ZoneInfo("UTC"))["facts"]
    assert facts.lower().startswith("bea from the board moved their stay")
    assert "Single in School" in facts
    assert "Double in School" in facts


def test_a_taken_place_is_not_moved_to(db, site, people, board):
    nora = bookings.book(db, people["nora"], Stay(day(3), day(5), in_bed(site["single"])))
    bookings.book(db, people["tom"], Stay(day(4), day(6), in_bed(site["double"])))
    db.commit()
    r = post(board, f"/planning/{nora.id}/move", place=f"bed:{site['double'].id}")
    assert r.status_code == 409
    assert [p.bed_id for p in fresh(db, nora).places] == [site["single"].id]
    assert db.scalars(select(Notification).where(Notification.kind == bookings.MOVED)).all() == []


def test_a_stay_that_has_begun_is_not_moved(db, site, people, bea):
    nora = bookings.book(db, people["nora"], Stay(day(0), day(3), in_bed(site["single"])))
    db.commit()
    later = datetime.now(UTC) + timedelta(days=1)
    with pytest.raises(bookings.BookingError, match="already begun"):
        bookings.move(db, bea, nora, in_bed(site["double"]), now=later)


def test_only_who_may_book_for_others_moves(db, site, people):
    nora = bookings.book(db, people["nora"], Stay(day(3), day(5), in_bed(site["single"])))
    with pytest.raises(bookings.NotAllowed):
        bookings.move(db, people["tom"], nora, in_bed(site["double"]))


def test_no_message_about_a_move_once_the_stay_is_cancelled(db, site, people, bea):
    nora = bookings.book(db, people["nora"], Stay(day(3), day(5), in_bed(site["single"])))
    bookings.move(db, bea, nora, in_bed(site["double"]))
    bookings.cancel(db, people["nora"], nora)
    db.commit()
    (told,) = db.scalars(select(Notification).where(Notification.kind == bookings.MOVED))
    assert messages.moved(db, told, datetime.now(UTC), ZoneInfo("UTC")) is DROP


# --- booking for a member -----------------------------------------------------------


def test_the_board_books_a_stay_for_a_member(db, site, people, board):
    nora = people["nora"]
    page = board.get("/planning").text
    assert "Book for a member" in page
    assert f'<option value="{nora.id}">Nora</option>' in page

    query = f"member={nora.id}&arrives={day(3)}&leaves={day(5)}&people=2"
    page = board.get(f"/bookings/new?{query}").text
    assert "A stay for Nora" in page
    assert f'name="member" value="{nora.id}"' in page
    assert "Bringing your own tent or van?" not in page  # that is Nora's to add

    r = post(board, "/bookings", member=str(nora.id), arrives=day(3).isoformat(),
             leaves=day(5).isoformat(), people="2", place=f"bed:{site['double'].id}")  # fmt: skip
    assert (r.status_code, r.headers["location"]) == (303, "/planning?done=booked_for")
    (made,) = db.scalars(select(Booking))
    assert (made.user_id, made.created_by, made.people) == (nora.id, board.member.id, 2)
