"""Booking on the web: what is free, booking, the member's own tent or van, sharing,
changing and cancelling, and what is shown when nothing is free.

The member books only as themselves; the rules are those of app.bookings.bookings,
tested in test_bookings.py. Who may open which page is in test_authz_matrix.py.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select
from tests.conftest import SERVER, sign_in

from app.base import members
from app.base.models import ConfigKV
from app.bookings import bookings, finding, places
from app.bookings.bookings import Place, Stay
from app.bookings.models import Booking, Tent, Van

NORA = f"@nora:{SERVER}"


def day(n: int) -> date:
    return datetime.now(UTC).date() + timedelta(days=n)


@pytest.fixture
def site(db):
    """The school with a single and a double bed, another single in the barn, a meadow
    with 3 camping spots and 1 parking spot, and the bell tent, which takes 2 spots."""
    school = places.create_space(db, places.SpaceSpec(name="School"))
    barn = places.create_space(db, places.SpaceSpec(name="Barn"))
    meadow = places.create_space(
        db, places.SpaceSpec(name="Meadow", camping_spots=3, parking_spots=1)
    )
    made = {
        "school": school,
        "barn": barn,
        "meadow": meadow,
        "single": places.create_bed(db, school, places.BedSpec(name="Single", capacity=1)),
        "double": places.create_bed(db, school, places.BedSpec(name="Double", capacity=2)),
        "loft": places.create_bed(db, barn, places.BedSpec(name="Loft", capacity=1)),
        "bell": places.create_community_tent(
            db, places.TentSpec(name="Bell tent", capacity=4, spots_needed=2)
        ),
    }
    db.commit()
    return made


@pytest.fixture
def tom(db, log_signer):
    m = members.add_member(db, f"@tom:{SERVER}", "Tom", signer=log_signer)
    db.commit()
    return m


@pytest.fixture
def web(client, fake_matrix, db, log_signer):
    """Nora, signed in."""
    client.member = members.add_member(db, NORA, "Nora", signer=log_signer)
    members.add_member(db, f"@bea:{SERVER}", "Bea", ("board",), signer=log_signer)
    db.commit()
    fake_matrix.user_id = NORA
    assert sign_in(client, fake_matrix).status_code == 303
    client.token = re.search(r'name="csrf_token" value="([0-9a-f]+)"', client.get("/").text)[1]
    return client


def labels(found: list[finding.Option]) -> list[str]:
    return [o.label for o in found]


def booked(db) -> list[Booking]:
    db.expire_all()
    return list(db.scalars(select(Booking).order_by(Booking.id)))


def post(client, url: str, **data):
    return client.post(url, data={"csrf_token": client.token, **data}, follow_redirects=False)


# --- what is free -------------------------------------------------------------------


def test_only_places_free_on_every_night_are_offered(db, site, tom, nora):
    assert labels(finding.options(db, nora, day(3), day(6), 1)) == [
        "Double in School",
        "Single in School",
        "Loft in Barn",
        "Bell tent, one of our tents, on Meadow",
    ]
    bookings.book(db, tom, Stay(day(5), day(8), (Place(1, bed=site["single"]),)))
    db.commit()
    # Taken on the last night only: still not offered.
    assert "Single in School" not in labels(finding.options(db, nora, day(3), day(6), 1))
    # From the day Tom leaves it is free again.
    assert "Single in School" in labels(finding.options(db, nora, day(8), day(9), 1))


def test_people_must_fit_and_beds_of_one_room_go_together(db, site, nora):
    assert labels(finding.options(db, nora, day(3), day(4), 2)) == [
        "Double in School",
        "Bell tent, one of our tents, on Meadow",
    ]
    bookings.book(db, nora, Stay(day(3), day(4), (Place(4, space=site["meadow"],
                                                         tent=site["bell"]),)))  # fmt: skip
    db.commit()
    tom = members.add_member(db, f"@tom:{SERVER}", "Tom")
    db.commit()
    # No single bed sleeps three: the school's beds together do, the barn's can't.
    (together,) = finding.options(db, tom, day(3), day(4), 3)
    assert together.label == "Double, Single in School"
    assert [(p.bed.name, p.people) for p in together.places] == [("Double", 2), ("Single", 1)]
    booking = bookings.book(db, tom, Stay(day(3), day(4), together.places))
    db.commit()
    assert booking.people == 3


def test_tents_and_vans_need_spots_left_on_every_night(db, site, nora, tom):
    green = places.add_own(db, nora, places.OwnSpec(kind="tent", name="Green", capacity=2))
    camper = places.add_own(db, nora, places.OwnSpec(kind="van", name="Camper", capacity=2))
    db.commit()
    found = labels(finding.options(db, nora, day(3), day(5), 2))
    assert "Your tent Green on Meadow" in found
    assert "Your van Camper on Meadow" in found
    assert not any(
        "Green" in o or "Camper" in o for o in labels(finding.options(db, tom, day(3), day(5), 2))
    )
    # The bell tent takes 2 of the 3 spots on one night: Nora's tent still fits, and
    # the one parking spot goes to Tom's van.
    bookings.book(db, tom, Stay(day(4), day(5), (Place(1, space=site["meadow"],
                                                         tent=site["bell"]),)))  # fmt: skip
    tom_van = places.add_own(db, tom, places.OwnSpec(kind="van", name="Bus", capacity=1))
    bookings.book(db, tom, Stay(day(3), day(4), (Place(1, space=site["meadow"], van=tom_van),)))
    db.commit()
    found = labels(finding.options(db, nora, day(3), day(5), 2))
    assert "Your tent Green on Meadow" in found
    assert "Your van Camper on Meadow" not in found
    places.add_own(db, nora, places.OwnSpec(kind="tent", name="Big", capacity=6,
                                                  spots_needed=2))  # fmt: skip
    db.commit()
    assert "Your tent Big on Meadow" not in labels(finding.options(db, nora, day(3), day(5), 2))
    assert green.owner_id == camper.owner_id == nora.id


def test_a_booking_being_changed_frees_its_own_places(db, site, nora):
    b = bookings.book(db, nora, Stay(day(3), day(5), (Place(2, bed=site["double"]),)))
    db.commit()
    assert "Double in School" not in labels(finding.options(db, nora, day(3), day(6), 2))
    assert "Double in School" in labels(finding.options(db, nora, day(3), day(6), 2, without=b))


def test_nearest_free_days_are_as_long_as_the_stay(db, site, nora, tom):
    ida = members.add_member(db, f"@ida:{SERVER}", "Ida")
    for who, bed in ((tom, "single"), (nora, "double"), (ida, "loft")):
        bookings.book(db, who, Stay(day(3), day(10), (Place(1, bed=site[bed]),)))
    places.archive_tent(db, site["bell"])
    db.commit()
    max_ = members.add_member(db, f"@max:{SERVER}", "Max")
    db.commit()
    assert finding.options(db, max_, day(8), day(10), 1) == []
    assert finding.nearest(db, max_, day(8), day(10), 1) == (day(10), day(12))
    # Earlier days count too, the closest first.
    assert finding.nearest(db, max_, day(4), day(6), 1) == (day(1), day(3))
    # Never days already over.
    assert finding.nearest(db, max_, day(3), day(9), 1) == (day(10), day(16))


def test_shared_places_show_the_room_left(db, site, nora, tom):
    bookings.book(db, tom, Stay(day(3), day(6), (Place(1, space=site["meadow"],
                  tent=site["bell"], open_to_share=True),)))  # fmt: skip
    bookings.book(db, nora, Stay(day(3), day(6), (Place(1, bed=site["double"]),)))
    db.commit()
    (s,) = finding.shared(db, nora, day(4), day(5))
    assert (s.member.id, s.name, s.room) == (tom.id, "Bell tent", 3)
    assert finding.shared(db, tom, day(4), day(5)) == []  # not one's own
    assert finding.shared(db, nora, day(6), day(8)) == []  # not on other nights


# --- the pages ------------------------------------------------------------------------


def test_a_member_books_a_tent_for_two(web, db, site):
    home = web.get("/bookings")
    assert "Book a stay" in home.text
    assert "No stays booked yet." in home.text
    page = web.get(f"/bookings/new?arrives={day(3)}&leaves={day(6)}&people=2")
    assert "3 nights · 2 people" in page.text
    assert "Bell tent, one of our tents, on Meadow" in page.text
    assert "Single in School" not in page.text  # sleeps 1
    assert "confirmed by Bea" in page.text
    r = post(web, "/bookings", arrives=str(day(3)), leaves=str(day(6)), people="2",
             place=f"tent:{site['bell'].id}@{site['meadow'].id}",
             note="arriving by train at 18:00")  # fmt: skip
    assert r.status_code == 303
    assert r.headers["location"] == "/bookings?done=requested"
    (b,) = booked(db)
    assert (b.user_id, b.people, b.note, b.confirmed_at) == (
        web.member.id,
        2,
        "arriving by train at 18:00",
        None,
    )
    listed = web.get("/bookings").text
    assert "Waiting for confirmation" in listed
    assert "Bell tent on Meadow" in listed


def test_a_place_taken_meanwhile_is_refused_and_chosen_again(web, db, site, tom):
    page = f"/bookings/new?arrives={day(3)}&leaves={day(4)}&people=1"
    assert "Single in School" in web.get(page).text
    bookings.book(db, tom, Stay(day(3), day(4), (Place(1, bed=site["single"]),)))
    db.commit()
    r = post(web, "/bookings", arrives=str(day(3)), leaves=str(day(4)), people="1",
             place=f"bed:{site['single'].id}")  # fmt: skip
    assert r.status_code == 409
    assert "isn&#39;t free any more" in r.text
    assert len(booked(db)) == 1


@pytest.mark.parametrize(
    ("query", "message"),
    [
        ("arrives=&leaves=&people=1", "Please choose the day you arrive"),
        (f"arrives={day(5)}&leaves={day(3)}&people=1", "The day of leaving has to be after"),
        (f"arrives={day(-3)}&leaves={day(-1)}&people=1", "Those days are already over"),
        (f"arrives={day(3)}&leaves={day(4)}&people=0", "Please say how many of you"),
        (f"arrives={day(3)}&leaves={day(4)}&people=x", "Please say how many of you"),
    ],
)
def test_days_and_people_are_checked(web, site, query, message):
    assert message in web.get(f"/bookings/new?{query}").text


def test_nothing_free_shows_the_nearest_days(web, db, site, tom):
    places.archive_tent(db, site["bell"])
    for bed in ("double",):
        bookings.book(db, tom, Stay(day(3), day(10), (Place(2, bed=site[bed]),)))
    db.commit()
    page = web.get(f"/bookings/new?arrives={day(4)}&leaves={day(6)}&people=2").text
    assert "Nothing is free for all of these nights." in page
    assert f"arrives={day(1)}&amp;leaves={day(3)}" in page  # before Tom comes is nearest


def test_own_tent_is_added_and_kept_for_next_time(web, db, site):
    r = post(web, "/bookings/own", arrives=str(day(3)), leaves=str(day(5)), people="2",
             kind="tent", name="Green tent", capacity="3", spots_needed="1")  # fmt: skip
    assert r.status_code == 303
    assert (
        r.headers["location"] == f"/bookings/new?arrives={day(3)}&leaves={day(5)}&people=2#places"
    )
    (tent,) = db.scalars(select(Tent).where(Tent.owner_id == web.member.id))
    assert (tent.name, tent.capacity) == ("Green tent", 3)
    assert "Your tent Green tent on Meadow" in web.get(r.headers["location"]).text
    again = post(web, "/bookings/own", arrives=str(day(3)), leaves=str(day(5)), people="2",
                 kind="tent", name="green TENT", capacity="2")  # fmt: skip
    assert again.status_code == 400
    assert "already have one called" in again.text
    bad = post(web, "/bookings/own", arrives=str(day(3)), leaves=str(day(5)), people="2",
               kind="boat", name="Ark", capacity="2")  # fmt: skip
    assert bad.status_code == 400
    assert list(db.scalars(select(Van))) == []


def test_offering_to_share_and_seeing_an_offer(web, db, site, tom):
    bookings.book(db, tom, Stay(day(3), day(6), (Place(1, space=site["meadow"],
                  tent=site["bell"], open_to_share=True),)))  # fmt: skip
    db.commit()
    page = web.get(f"/bookings/new?arrives={day(4)}&leaves={day(5)}&people=1").text
    assert "Tom: Bell tent, room for 3 more" in page
    assert "matrix:u/tom:" in page
    post(web, "/bookings", arrives=str(day(4)), leaves=str(day(5)), people="1",
         place=f"bed:{site['loft'].id}", share="on")  # fmt: skip
    (_, mine) = booked(db)
    assert [p.open_to_share for p in mine.places] == [True]


def test_change_and_cancel_ones_own_booking(web, db, site):
    post(web, "/bookings", arrives=str(day(3)), leaves=str(day(5)), people="1",
         place=f"bed:{site['single'].id}")  # fmt: skip
    (b,) = booked(db)
    b.confirmed_at = b.created_at
    db.commit()
    page = web.get(f"/bookings/{b.id}").text
    assert "Change your stay" in page
    assert "Single in School" in page
    r = post(web, f"/bookings/{b.id}", arrives=str(day(3)), leaves=str(day(6)), people="2",
             place=f"bed:{site['double'].id}")  # fmt: skip
    assert r.headers["location"] == "/bookings?done=changed_again"
    (b,) = booked(db)
    assert (b.leaves_on, b.people, b.confirmed_at) == (day(6), 2, None)
    assert "Yes, cancel it" in web.get(f"/bookings/{b.id}/cancel").text
    r = post(web, f"/bookings/{b.id}/cancel")
    assert r.headers["location"] == "/bookings?done=cancelled"
    (b,) = booked(db)
    assert b.cancelled_at is not None
    assert "Cancelled" in web.get("/bookings").text


def test_declined_shows_the_reason(web, db, site, log_signer):
    post(web, "/bookings", arrives=str(day(3)), leaves=str(day(5)), people="1",
         place=f"bed:{site['single'].id}")  # fmt: skip
    (b,) = booked(db)
    bea = members.get_by_matrix_id(db, f"@bea:{SERVER}")
    bookings.decline(db, bea, b, "the school is closed that week")
    db.commit()
    assert "Declined: the school is closed that week" in web.get("/bookings").text


def test_without_confirmation_a_booking_counts_at_once(web, db, site):
    db.add(ConfigKV(key=bookings.SETTINGS_KEY, value_json={"needs_confirmation": False}))
    db.commit()
    page = web.get(f"/bookings/new?arrives={day(3)}&leaves={day(4)}&people=1").text
    assert "Your booking counts at once." in page
    r = post(web, "/bookings", arrives=str(day(3)), leaves=str(day(4)), people="1",
             place=f"bed:{site['single'].id}")  # fmt: skip
    assert r.headers["location"] == "/bookings?done=booked"
    assert booked(db)[0].is_confirmed


def test_member_text_is_escaped(web, db, site):
    post(web, "/bookings", arrives=str(day(3)), leaves=str(day(4)), people="1",
         place=f"bed:{site['single'].id}", note="<b>hi</b>")  # fmt: skip
    page = web.get("/bookings").text
    assert "<b>hi</b>" not in page
    assert "&lt;b&gt;hi&lt;/b&gt;" in page
