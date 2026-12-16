"""Bookings: who stays when and where, and who may book, confirm and book for others.

Tries to give a place away twice, also at the same moment, to fit too many people
and to confirm without the right; all are refused, and the people per night are
counted right each time. Also changes and their new confirmation, declining,
cancelling, the community setting without confirmation, removing old names, the
settings page and archiving a place that bookings still use.
"""

from __future__ import annotations

import re
import threading
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from tests.conftest import SERVER, sign_in

from app.base import members
from app.base.models import ConfigKV, DecisionLog
from app.bookings import bookings, places, upkeep
from app.bookings.bookings import Place, Stay
from app.bookings.models import Booking, Tent, Van

ADMIN = f"@ada:{SERVER}"


@pytest.fixture
def people(db, log_signer):
    """Nora and Tom are members, Bea is on the board, Vic a visitor."""
    made = {
        "nora": members.add_member(db, f"@nora:{SERVER}", "Nora", signer=log_signer),
        "tom": members.add_member(db, f"@tom:{SERVER}", "Tom", signer=log_signer),
        "bea": members.add_member(db, f"@bea:{SERVER}", "Bea", ("board",), signer=log_signer),
        "vic": members.add_member(
            db, f"@vic:{SERVER}", "Vic", signer=log_signer, first_role="visitor"
        ),
    }
    db.commit()
    return made


@pytest.fixture
def site(db):
    """The school with a single and a double bed, a meadow with 3 camping spots and
    1 parking spot, and the community's bell tent, which takes 2 spots."""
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


def day(n: int) -> date:
    return datetime.now(UTC).date() + timedelta(days=n)


def stay(first: int, leaving: int, *places_: Place, note: str | None = None) -> Stay:
    return Stay(day(first), day(leaving), tuple(places_), note)


def in_bed(bed, people: int = 1) -> Place:
    return Place(people, bed=bed)


def nights(db, first: int, last: int) -> list[int]:
    return list(bookings.people_per_night(db, day(first), day(last)).values())


def own(db, member, kind, **values):
    thing = kind(owner_id=member.id, **values)
    db.add(thing)
    db.flush()
    return thing


# --- places are given once -----------------------------------------------------------


def test_a_bed_is_given_once_per_night(db, people, site):
    first = bookings.book(db, people["nora"], stay(10, 13, in_bed(site["single"])))
    with pytest.raises(bookings.Taken, match="Single is already booked then"):
        bookings.book(db, people["tom"], stay(12, 14, in_bed(site["single"])))
    # The day Nora leaves, the bed is free for the night.
    bookings.book(db, people["tom"], stay(13, 14, in_bed(site["single"])))
    bookings.confirm(db, people["bea"], first)
    db.commit()
    assert nights(db, 9, 14) == [0, 1, 1, 1, 0, 0]


def test_people_must_fit_in_the_bed_tent_or_van(db, people, site):
    with pytest.raises(bookings.BookingError, match="Double sleeps 2, not 3"):
        bookings.book(db, people["nora"], stay(1, 2, in_bed(site["double"], 3)))
    van = own(db, people["nora"], Van, name="Bulli", capacity=2)
    with pytest.raises(bookings.BookingError, match="Bulli sleeps 2, not 4"):
        bookings.book(
            db, people["nora"], stay(1, 2, Place(4, van=van, space=site["meadow"])),
        )  # fmt: skip
    db.commit()
    assert db.scalar(select(Booking.id)) is None
    assert nights(db, 1, 1) == [0]


def test_tents_and_vans_must_fit_in_the_spots_left(db, people, site):
    meadow = site["meadow"]
    bookings.book(db, people["nora"], stay(1, 4, Place(3, tent=site["bell"], space=meadow)))
    toms = own(db, people["tom"], Tent, property_id=meadow.property_id, name="Toms", capacity=1)
    bookings.book(db, people["tom"], stay(3, 5, Place(1, tent=toms, space=meadow)))
    vics = own(db, people["vic"], Tent, property_id=meadow.property_id, name="Vics", capacity=1)
    with pytest.raises(bookings.Taken, match="Meadow has no camping spot left on the night of"):
        bookings.book(db, people["vic"], stay(2, 4, Place(1, tent=vics, space=meadow)))
    bulli = own(db, people["vic"], Van, name="Bulli", capacity=2)
    bookings.book(db, people["vic"], stay(2, 4, Place(2, van=bulli, space=meadow)))
    t3 = own(db, people["bea"], Van, name="T3", capacity=2)
    with pytest.raises(bookings.Taken, match="no parking spot left"):
        bookings.book(db, people["bea"], stay(3, 4, Place(1, van=t3, space=meadow)))


def test_a_community_tent_is_one_booking_and_a_van_is_its_owners(db, people, site):
    meadow, bell = site["meadow"], site["bell"]
    bookings.book(db, people["nora"], stay(1, 3, Place(2, tent=bell, space=meadow)))
    with pytest.raises(bookings.Taken, match="Bell tent is already booked then"):
        bookings.book(db, people["tom"], stay(2, 3, Place(1, tent=bell, space=meadow)))
    noras = own(db, people["nora"], Van, name="Bulli", capacity=2)
    with pytest.raises(bookings.BookingError, match="Bulli isn't yours to sleep in"):
        bookings.book(db, people["tom"], stay(5, 6, Place(1, van=noras, space=meadow)))
    with pytest.raises(bookings.BookingError, match="a bed, or a tent or a van on a space"):
        bookings.book(db, people["tom"], stay(5, 6, Place(1, tent=bell)))


def test_a_booking_needs_a_place_and_sane_days(db, people, site):
    nora = people["nora"]
    with pytest.raises(bookings.BookingError, match="choose where to sleep"):
        bookings.book(db, nora, stay(1, 2))
    with pytest.raises(bookings.BookingError, match="day of leaving has to be after"):
        bookings.book(db, nora, stay(2, 2, in_bed(site["single"])))
    with pytest.raises(bookings.BookingError, match="already over"):
        bookings.book(db, nora, stay(-3, -1, in_bed(site["single"])))
    with pytest.raises(bookings.BookingError, match="two years ahead"):
        bookings.book(db, nora, stay(800, 801, in_bed(site["single"])))
    with pytest.raises(bookings.BookingError, match="chosen twice"):
        bookings.book(db, nora, stay(1, 2, in_bed(site["single"]), in_bed(site["single"])))
    places.archive_bed(db, site["single"])
    with pytest.raises(bookings.BookingError, match="Single isn't offered any more"):
        bookings.book(db, nora, stay(1, 2, in_bed(site["single"])))


def test_a_member_has_one_booking_at_a_time(db, people, site):
    nora = people["nora"]
    bookings.book(db, nora, stay(5, 8, in_bed(site["single"])))
    with pytest.raises(bookings.Taken, match="already a booking for these days"):
        bookings.book(db, nora, stay(7, 9, in_bed(site["double"])))
    bookings.book(db, nora, stay(8, 9, in_bed(site["double"])))
    db.commit()
    # The database refuses it too, without the service.
    with pytest.raises(IntegrityError, match="ex_booking_overlap"):
        db.execute(
            text(
                "INSERT INTO booking (user_id, arrives_on, leaves_on, created_at) "
                "VALUES (:u, :a, :l, now())"
            ),
            {"u": nora.id, "a": day(6), "l": day(7)},
        )
    db.rollback()


def _at_the_same_moment(app, first, second):
    """Run `first` and keep its transaction open while `second` starts in another;
    then commit `first`. Returns what `second` raised, if anything."""
    outcome: dict[str, BaseException | None] = {}
    sm = app.state.sessionmaker
    with sm() as one:
        first(one)
        one.flush()

        def run() -> None:
            with sm() as two:
                try:
                    second(two)
                    two.commit()
                    outcome["error"] = None
                except BaseException as e:
                    two.rollback()
                    outcome["error"] = e

        other = threading.Thread(target=run)
        other.start()
        other.join(timeout=1)
        assert other.is_alive(), "the second booking should wait for the first"
        one.commit()
        other.join(timeout=10)
    return outcome["error"]


def test_two_people_booking_the_last_bed_at_once(app, db, people, site):
    def nora(session):
        member, bed = (session.merge(x) for x in (people["nora"], site["single"]))
        bookings.book(session, member, stay(3, 5, in_bed(bed)))

    def tom(session):
        member, bed = (session.merge(x) for x in (people["tom"], site["single"]))
        bookings.book(session, member, stay(4, 6, in_bed(bed)))

    error = _at_the_same_moment(app, nora, tom)
    assert isinstance(error, bookings.Taken), error
    db.expire_all()
    assert len(db.scalars(select(Booking)).all()) == 1


def test_the_last_camping_spot_at_once(app, db, people, site):
    def tent_of(session, who, name):
        member, meadow = session.merge(people[who]), session.merge(site["meadow"])
        tent = own(session, member, Tent, property_id=meadow.property_id, name=name, capacity=1,
                   spots_needed=2)  # fmt: skip
        bookings.book(session, member, stay(3, 4, Place(1, tent=tent, space=meadow)))

    error = _at_the_same_moment(
        app, lambda s: tent_of(s, "nora", "A"), lambda s: tent_of(s, "tom", "B")
    )
    assert isinstance(error, bookings.Taken), error


def test_the_same_member_twice_at_once(app, db, people, site):
    def book(bed_name):
        def run(session):
            member, bed = session.merge(people["nora"]), session.merge(site[bed_name])
            bookings.book(session, member, stay(3, 5, in_bed(bed)))

        return run

    error = _at_the_same_moment(app, book("single"), book("double"))
    assert isinstance(error, bookings.Taken), error


# --- confirming ----------------------------------------------------------------------


def test_only_who_may_confirm_confirms_and_requests_dont_count(db, people, site):
    booking = bookings.book(db, people["nora"], stay(1, 3, in_bed(site["double"], 2)))
    assert booking.confirmed_at is None
    for who in ("nora", "tom", "vic"):
        with pytest.raises(bookings.NotAllowed, match="does not include confirming"):
            bookings.confirm(db, people[who], booking)
    db.commit()
    assert nights(db, 1, 2) == [0, 0]
    bookings.confirm(db, people["bea"], booking)
    db.commit()
    assert nights(db, 1, 2) == [2, 2]
    with pytest.raises(bookings.BookingError, match="already confirmed"):
        bookings.confirm(db, people["bea"], booking)


def test_declining_needs_a_reason_and_frees_the_place(db, people, site):
    booking = bookings.book(db, people["nora"], stay(1, 3, in_bed(site["single"])))
    with pytest.raises(bookings.NotAllowed):
        bookings.decline(db, people["tom"], booking, "full")
    with pytest.raises(bookings.BookingError, match="give a reason"):
        bookings.decline(db, people["bea"], booking, "  ")
    bookings.decline(db, people["bea"], booking, "The school is closed that week")
    assert booking.decline_reason == "The school is closed that week"
    bookings.book(db, people["tom"], stay(1, 3, in_bed(site["single"])))
    with pytest.raises(bookings.BookingError, match="was declined"):
        bookings.confirm(db, people["bea"], booking)


def test_cancelling_frees_the_place_and_is_for_the_member_or_the_board(db, people, site):
    booking = bookings.book(db, people["nora"], stay(1, 3, in_bed(site["single"])))
    with pytest.raises(bookings.NotAllowed, match="only the person who booked it"):
        bookings.cancel(db, people["tom"], booking)
    bookings.cancel(db, people["nora"], booking)
    toms = bookings.book(db, people["tom"], stay(1, 3, in_bed(site["single"])))
    bookings.cancel(db, people["bea"], toms)
    assert toms.cancelled_by == people["bea"].id
    with pytest.raises(bookings.BookingError, match="was cancelled"):
        bookings.cancel(db, people["tom"], toms)


def test_without_confirmation_a_booking_counts_at_once(db, people, site):
    db.add(ConfigKV(key=bookings.SETTINGS_KEY, value_json={"needs_confirmation": False}))
    booking = bookings.book(db, people["vic"], stay(1, 2, in_bed(site["single"])))
    db.commit()
    assert booking.is_confirmed
    assert nights(db, 1, 1) == [1]


def test_a_stay_booked_by_who_may_confirm_counts_at_once(db, people, site):
    """The board would only confirm its own stay: it is confirmed by booking it."""
    beas = bookings.book(db, people["bea"], stay(1, 3, in_bed(site["single"])))
    assert beas.is_confirmed
    assert beas.confirmed_by == people["bea"].id
    for_nora = bookings.book(
        db, people["bea"], stay(1, 3, in_bed(site["double"])), member=people["nora"]
    )
    assert for_nora.is_confirmed
    assert for_nora.confirmed_by == people["bea"].id
    db.commit()
    assert nights(db, 1, 2) == [2, 2]


def test_a_stay_changed_by_who_may_confirm_stays_confirmed(db, people, site):
    beas = bookings.book(db, people["bea"], stay(1, 3, in_bed(site["single"])))
    assert not bookings.change(db, people["bea"], beas, stay(2, 5, in_bed(site["single"])))
    assert beas.is_confirmed
    noras = bookings.book(db, people["nora"], stay(1, 3, in_bed(site["double"])))
    assert not noras.is_confirmed
    assert not bookings.change(db, people["bea"], noras, stay(1, 4, in_bed(site["double"])))
    assert noras.confirmed_by == people["bea"].id


def test_without_the_right_to_book_nobody_books(db, people, site):
    db.execute(text("DELETE FROM role_permission WHERE permission = 'book'"))
    db.expire_all()
    with pytest.raises(bookings.NotAllowed, match="does not include booking a stay"):
        bookings.book(db, people["nora"], stay(1, 2, in_bed(site["single"])))


# --- changing ------------------------------------------------------------------------


def test_fewer_people_or_leaving_earlier_keeps_the_confirmation(db, people, site):
    booking = bookings.book(db, people["nora"], stay(1, 5, in_bed(site["double"], 2)))
    bookings.confirm(db, people["bea"], booking)
    assert not bookings.change(db, people["nora"], booking, stay(1, 4, in_bed(site["double"], 1)))
    db.commit()
    assert booking.is_confirmed
    assert nights(db, 1, 4) == [1, 1, 1, 0]


@pytest.mark.parametrize(
    "changed",
    [
        lambda s: stay(2, 5, in_bed(s["double"], 2)),  # arriving later
        lambda s: stay(1, 6, in_bed(s["double"], 2)),  # leaving later
        lambda s: stay(1, 5, in_bed(s["double"], 1), in_bed(s["single"])),  # more people
        lambda s: stay(1, 5, in_bed(s["single"])),  # another place
    ],
)
def test_other_days_places_or_more_people_need_a_new_confirmation(db, people, site, changed):
    booking = bookings.book(db, people["nora"], stay(1, 5, in_bed(site["double"], 2)))
    bookings.confirm(db, people["bea"], booking)
    assert bookings.change(db, people["nora"], booking, changed(site))
    db.commit()
    assert booking.confirmed_at is None
    assert booking.holds_places
    assert nights(db, 1, 5) == [0, 0, 0, 0, 0]


def test_a_change_is_checked_like_a_booking(db, people, site):
    noras = bookings.book(db, people["nora"], stay(1, 3, in_bed(site["single"])))
    toms = bookings.book(db, people["tom"], stay(1, 3, in_bed(site["double"])))
    with pytest.raises(bookings.Taken, match="Single is already booked"):
        bookings.change(db, people["tom"], toms, stay(1, 3, in_bed(site["single"])))
    with pytest.raises(bookings.NotAllowed):
        bookings.change(db, people["tom"], noras, stay(1, 2, in_bed(site["single"])))
    # Its own nights don't stand in its way.
    bookings.change(db, people["nora"], noras, stay(1, 4, in_bed(site["single"])))
    db.commit()
    assert [p.bed_id for p in toms.places] == [site["double"].id]


# --- booking for others --------------------------------------------------------------


def test_the_board_books_for_other_members(db, people, site):
    with pytest.raises(bookings.NotAllowed, match="booking for someone else"):
        bookings.book(
            db, people["tom"], stay(1, 2, in_bed(site["single"])),
            member=people["nora"],
        )  # fmt: skip
    for_nora = bookings.book(
        db, people["bea"], stay(1, 2, in_bed(site["single"])),
        member=people["nora"],
    )  # fmt: skip
    assert (for_nora.user_id, for_nora.created_by) == (people["nora"].id, people["bea"].id)
    choir = bookings.book(
        db, people["bea"],
        stay(1, 3, in_bed(site["double"], 2), Place(4, tent=site["bell"], space=site["meadow"])),
        member=people["tom"],
    )  # fmt: skip
    db.commit()
    assert (choir.user_id, choir.people) == (people["tom"].id, 6)
    assert nights(db, 1, 2) == [7, 6]


# --- arriving and leaving ------------------------------------------------------------


def test_once_someone_arrived_or_left_the_real_days_count(db, people, site):
    booking = bookings.book(db, people["nora"], stay(0, 5, in_bed(site["single"])))
    bookings.confirm(db, people["bea"], booking)
    booking.arrived_at = datetime.combine(day(1), datetime.min.time(), UTC).replace(hour=15)
    booking.left_at = datetime.combine(day(3), datetime.min.time(), UTC).replace(hour=10)
    db.commit()
    assert nights(db, 0, 4) == [0, 1, 1, 0, 0]


# --- names are kept for a year -------------------------------------------------------


def test_old_names_are_removed_and_the_counts_stay(db, people, site):
    noras = bookings.book(
        db, people["nora"], stay(1, 3, in_bed(site["single"]), note="with my dog")
    )
    van = own(db, people["tom"], Van, name="Bulli", capacity=2)
    toms = bookings.book(db, people["tom"], stay(1, 3, Place(2, van=van, space=site["meadow"])))
    bookings.book(db, people["bea"], stay(1, 2, in_bed(site["double"], 2)))
    for b in (noras, toms):
        bookings.confirm(db, people["bea"], b)
    db.commit()
    counted = nights(db, 1, 2)

    assert bookings.remove_old_names(db, datetime.now(UTC) + timedelta(days=360)) == 0
    later = datetime.now(UTC) + timedelta(days=3 + 365 + 1)
    assert bookings.remove_old_names(db, later) == 3
    db.commit()

    for b in db.scalars(select(Booking)):
        assert (b.user_id, b.note, b.confirmed_by, b.created_by) == (None,) * 4
        assert b.names_removed_at is not None
    assert [(p.van_id, p.space_id) for p in db.get(Booking, toms.id).places] == [
        (None, site["meadow"].id)
    ]
    assert nights(db, 1, 2) == counted == [5, 3]
    assert bookings.remove_old_names(db, later) == 0


def test_how_long_names_are_kept_is_a_setting(db, people, site):
    db.add(ConfigKV(key=bookings.SETTINGS_KEY, value_json={"names_kept_days": 30}))
    bookings.book(db, people["nora"], stay(1, 2, in_bed(site["single"])))
    db.commit()
    assert bookings.remove_old_names(db, datetime.now(UTC) + timedelta(days=2 + 31 + 1)) == 1


# --- what a member downloads --------------------------------------------------------


def test_the_members_export_has_their_bookings_without_who_decided(db, people, site):
    booking = bookings.book(db, people["nora"], stay(1, 3, in_bed(site["double"], 2)))
    bookings.decline(db, people["bea"], booking, "We are full")
    [row] = upkeep.export(db, people["nora"])["bookings"]
    assert row["places"] == [{"where": "Double, School", "people": 2}]
    assert row["decline_reason"] == "We are full"
    assert "declined_by" not in row
    assert upkeep.export(db, people["tom"]) == {"bookings": [], "checklist_ticks": []}


# --- the settings page ---------------------------------------------------------------


@pytest.fixture
def admin(client, fake_matrix, db, log_signer):
    client.member = members.add_member(db, ADMIN, "Ada", ("admin",), signer=log_signer)
    db.commit()
    fake_matrix.user_id = ADMIN
    assert sign_in(client, fake_matrix).status_code == 303
    client.token = re.search(r'name="csrf_token" value="([0-9a-f]+)"', client.get("/").text)[1]
    return client


def post(client, url, data=None):
    data = {**(data or {}), "csrf_token": client.token}
    return client.post(url, data=data, follow_redirects=False)


def test_an_admin_sets_how_bookings_work_and_it_is_signed(admin, db):
    page = admin.get("/admin/places").text
    assert "Bookings need a confirmation" in page
    assert 'value="365"' in page
    r = post(admin, "/admin/places/bookings", {"names_kept_days": "10"})
    assert r.status_code == 422
    assert "greater than or equal to 30" in r.text
    r = post(admin, "/admin/places/bookings", {"names_kept_days": "400"})
    assert r.status_code == 303
    db.expire_all()
    assert bookings.settings(db) == bookings.BookingSettings(
        needs_confirmation=False, names_kept_days=400
    )
    [logged] = db.scalars(
        select(DecisionLog).where(DecisionLog.kind == "config.changed").order_by(DecisionLog.seq)
    ).all()
    assert logged.payload_json["key"] == "bookings"
    assert logged.payload_json["new"] == {
        "needs_confirmation": False, "names_kept_days": 400, "asks_at": "19:00",
        "reminds_board_after_days": 2, "tells_before_arrival_days": 2, "weekly_post_on": 0,
    }  # fmt: skip


def test_archiving_a_bed_with_bookings_shows_them_first(admin, db, people, site):
    bookings.book(db, people["nora"], stay(2, 4, in_bed(site["single"])))
    db.commit()
    r = post(admin, f"/admin/places/beds/{site['single'].id}/archive")
    assert r.status_code == 200
    assert "Archive Single?" in r.text
    assert "Nora:" in r.text
    db.expire_all()
    assert site["single"].is_active
    r = post(admin, f"/admin/places/beds/{site['single'].id}/archive", {"anyway": "yes"})
    assert r.status_code == 303
    db.expire_all()
    assert not db.get(type(site["single"]), site["single"].id).is_active
    # A place without bookings is archived at once, as before.
    r = post(admin, f"/admin/places/beds/{site['double'].id}/archive")
    assert r.status_code == 303


def test_a_bed_someone_booked_cannot_be_deleted(db, people, site):
    bookings.book(db, people["nora"], stay(2, 4, in_bed(site["single"])))
    db.commit()
    with pytest.raises(places.HasHistory):
        places.delete_bed(db, site["single"])
