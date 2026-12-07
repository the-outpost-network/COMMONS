"""The places to sleep: the settings page, the rules behind it, and config.changed logging.

Covers spaces with spots, beds in a space, the community's tents, unique active names,
archive/restore, delete, a rented space whose name stays with Things to rent, what
the database refuses, and that every change is signed with who made it. Who may call
which route is in tests/test_authz_matrix.py.
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from tests.conftest import SERVER, sign_in

from app.base import audit, members
from app.base.models import DecisionLog, Space
from app.bookings import places
from app.bookings.models import Bed, Tent, Van
from app.rentals import rentables

ADMIN = f"@ada:{SERVER}"
NORA = f"@nora:{SERVER}"


def csrf(client) -> str:
    return re.search(r'name="csrf_token" value="([0-9a-f]+)"', client.get("/").text).group(1)


@pytest.fixture
def admin(client, fake_matrix, db, log_signer):
    client.member = members.add_member(db, ADMIN, "Ada", ("admin",), signer=log_signer)
    db.commit()
    fake_matrix.user_id = ADMIN
    assert sign_in(client, fake_matrix).status_code == 303
    client.token = csrf(client)
    return client


@pytest.fixture
def school(db):
    space = places.create_space(db, places.SpaceSpec(name="School", description="Upstairs"))
    db.commit()
    return space


@pytest.fixture
def bunk(db, school):
    bed = places.create_bed(db, school, places.BedSpec(name="Bunk 1", capacity=1))
    db.commit()
    return bed


@pytest.fixture
def bell(db):
    tent = places.create_community_tent(
        db, places.TentSpec(name="Bell tent", capacity=4, spots_needed=2)
    )
    db.commit()
    return tent


def changes(db) -> list[DecisionLog]:
    db.expire_all()
    q = select(DecisionLog).where(DecisionLog.kind == "config.changed").order_by(DecisionLog.seq)
    return list(db.scalars(q))


def post(client, url, data=None):
    return client.post(
        url, data={**(data or {}), "csrf_token": client.token}, follow_redirects=False
    )


# -- the rules -------------------------------------------------------------------


def test_a_space_gets_an_id_from_its_name_and_spots(db):
    meadow = places.create_space(
        db, places.SpaceSpec(name="Lower meadow", camping_spots=6, parking_spots=2)
    )
    assert (meadow.slug, meadow.camping_spots, meadow.parking_spots) == ("lower-meadow", 6, 2)
    again = places.create_space(db, places.SpaceSpec(name="Lower  Meadow!"))
    assert again.slug == "lower-meadow-2"


def test_active_names_are_unique_where_people_choose(db, school, bunk, bell):
    with pytest.raises(places.PlacesError, match="already a space called School"):
        places.create_space(db, places.SpaceSpec(name="SCHOOL"))
    with pytest.raises(places.PlacesError, match="School already has a bed called Bunk 1"):
        places.create_bed(db, school, places.BedSpec(name="bunk 1", capacity=2))
    with pytest.raises(places.PlacesError, match="already a tent called Bell tent"):
        places.create_community_tent(db, places.TentSpec(name="Bell Tent", capacity=2))
    # The same bed name in another space is fine, and an archived name is free again.
    barn = places.create_space(db, places.SpaceSpec(name="Barn"))
    places.create_bed(db, barn, places.BedSpec(name="Bunk 1", capacity=1))
    places.archive_tent(db, bell)
    places.create_community_tent(db, places.TentSpec(name="Bell tent", capacity=2))
    with pytest.raises(places.PlacesError, match="already a tent called Bell tent"):
        places.restore_tent(db, bell)


def test_an_archived_space_takes_no_new_beds(db, school):
    places.archive_space(db, school)
    with pytest.raises(places.PlacesError, match="School is archived"):
        places.create_bed(db, school, places.BedSpec(name="Cot", capacity=1))
    places.restore_space(db, school)
    assert places.create_bed(db, school, places.BedSpec(name="Cot", capacity=1)).space is school


def test_a_rented_space_keeps_its_name_from_things_to_rent(db):
    theatre = rentables.create(db, rentables.ThingSpec(name="Theatre", type="space"))
    space = db.scalar(select(Space).where(Space.slug == theatre.slug))
    places.update_space(
        db, space, places.SpaceSpec(name="Renamed", description="x", camping_spots=3)
    )
    assert (space.name, space.description, space.camping_spots) == ("Theatre", "", 3)
    with pytest.raises(places.PlacesError, match="under Things to rent"):
        places.archive_space(db, space)
    # A change under Things to rent keeps the spots set here.
    rentables.update(db, theatre, rentables.ThingSpec(name="Big theatre", type="space"))
    assert (space.name, space.camping_spots) == ("Big theatre", 3)


def test_a_new_thing_to_rent_never_takes_over_a_space_added_here(db, school):
    thing = rentables.create(db, rentables.ThingSpec(name="School", type="space"))
    assert thing.slug == "school-2"
    db.refresh(school)
    assert (school.rentable, school.name) == (False, "School")


def test_the_database_refuses_impossible_places(db, school):
    nora = members.add_member(db, NORA, "Nora")
    db.flush()
    ids = {"space": school.id, "property": school.property_id, "nora": nora.id}
    bad = [
        "UPDATE space SET camping_spots = -1",
        "INSERT INTO bed (space_id, name, capacity) VALUES (:space, 'x', 0)",
        "INSERT INTO tent (property_id, name, capacity, spots_needed)"
        " VALUES (:property, 'x', 2, 0)",
        "INSERT INTO van (owner_id, name, capacity) VALUES (:nora, 'x', 21)",
    ]
    for sql in bad:
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(text(sql), ids)


def test_a_van_and_a_tent_can_belong_to_a_member(db, school):
    nora = members.add_member(db, NORA, "Nora")
    db.flush()
    db.add_all(
        [
            Van(owner_id=nora.id, name="Nora's van", capacity=2),
            Tent(property_id=school.property_id, owner_id=nora.id, name="Dome", capacity=2),
        ]
    )
    db.flush()
    # The community's tents are only those without an owner.
    assert places.community_tents(db) == []
    assert db.scalar(select(Tent.spots_needed)) == 1


# -- the page ----------------------------------------------------------------------


def test_list_page_shows_spaces_beds_spots_and_tents(admin, school, bunk, bell):
    page = admin.get("/admin/places").text
    assert 'aria-current="page">Places to sleep' in page
    parts = ("School", "Bunk 1, sleeps 1", "Room for tents and vans: None", "Bell tent",
             "sleeps 4, takes 2 camping spots", "/admin/places/spaces/new")  # fmt: skip
    for part in parts:
        assert part in page


def test_a_member_does_not_see_the_page_in_the_menu(client, fake_matrix, db, log_signer):
    members.add_member(db, NORA, "Nora", signer=log_signer)
    db.commit()
    fake_matrix.user_id = NORA
    sign_in(client, fake_matrix)
    assert "/admin/places" not in client.get("/").text
    assert client.get("/admin/places").status_code == 403


def test_add_a_meadow_a_bed_and_a_tent_logs_who_and_what(admin, db, school):
    meadow = {"name": "Meadow", "description": "", "camping_spots": "8", "parking_spots": "3"}
    r = post(admin, "/admin/places/spaces", meadow)
    assert (r.status_code, r.headers["location"]) == (303, "/admin/places?done=space_added")
    r = post(admin, f"/admin/places/spaces/{school.id}/beds", {"name": "Double", "capacity": "2"})
    assert r.headers["location"] == "/admin/places?done=bed_added"
    post(admin, "/admin/places/tents", {"name": "Dome", "capacity": "2", "spots_needed": "1"})
    assert "Tent added." in admin.get("/admin/places?done=tent_added").text

    meadow = db.scalar(select(Space).where(Space.slug == "meadow"))
    assert (meadow.camping_spots, meadow.parking_spots) == (8, 3)
    bed = db.scalar(select(Bed).where(Bed.name == "Double"))
    tent = db.scalar(select(Tent).where(Tent.name == "Dome"))
    logged = [(e.payload_json["key"], e.payload_json["old"], e.actor_user_id) for e in changes(db)]
    assert logged == [
        ("space.meadow", None, admin.member.id),
        (f"bed.{bed.id}", None, admin.member.id),
        (f"tent.{tent.id}", None, admin.member.id),
    ]
    assert changes(db)[1].payload_json["new"] == {
        "name": "Double", "space": "school", "capacity": 2, "archived": False,
    }  # fmt: skip
    summaries = [audit.summarize(e.kind, e.payload_json) for e in changes(db)]
    assert summaries == ["Added the space Meadow", "Added the bed Double", "Added the tent Dome"]


@pytest.mark.parametrize(
    ("url", "data", "message"),
    [
        ("/admin/places/spaces", {"name": "", "camping_spots": "1"}, "Required."),
        ("/admin/places/spaces", {"name": "Field", "camping_spots": "-1"}, "or equal to 0"),
        ("/admin/places/spaces", {"name": "Field", "parking_spots": "x"}, "valid integer"),
        ("/admin/places/tents", {"name": "Big", "capacity": "21", "spots_needed": "1"},
         "less than or equal to 20"),
        ("/admin/places/tents", {"name": "Big", "capacity": "2", "spots_needed": "0"},
         "greater than or equal to 1"),
    ],
)  # fmt: skip
def test_form_errors_save_and_log_nothing(admin, db, url, data, message):
    r = post(admin, url, data)
    assert r.status_code == 400
    assert message in r.text
    assert changes(db) == []


def test_a_bed_with_a_taken_name_is_refused_on_the_form(admin, db, school, bunk):
    r = post(admin, f"/admin/places/spaces/{school.id}/beds", {"name": "BUNK 1", "capacity": "1"})
    assert r.status_code == 400
    assert "School already has a bed called Bunk 1" in r.text
    assert changes(db) == []


def test_names_are_escaped(admin, db):
    post(admin, "/admin/places/tents", {"name": "<b>x</b>", "capacity": "2", "spots_needed": "1"})
    page = admin.get("/admin/places").text
    assert "&lt;b&gt;x&lt;/b&gt;" in page
    assert "<b>x</b>" not in page


def test_edit_logs_old_and_new_and_no_change_logs_nothing(admin, db, school, bunk, bell):
    same = {"name": "School", "description": "Upstairs", "camping_spots": "0", "parking_spots": "0"}
    assert post(admin, f"/admin/places/spaces/{school.id}", same).status_code == 303
    assert changes(db) == []
    post(admin, f"/admin/places/spaces/{school.id}", {**same, "parking_spots": "4"})
    post(admin, f"/admin/places/beds/{bunk.id}", {"name": "Bunk 1", "capacity": "2"})
    bell_form = {"name": "Bell", "capacity": "4", "spots_needed": "2"}
    post(admin, f"/admin/places/tents/{bell.id}", bell_form)
    summaries = [audit.summarize(e.kind, e.payload_json) for e in changes(db)]
    assert summaries == [
        "Changed the space School: parking spots",
        "Changed the bed Bunk 1: sleeps",
        "Changed the tent Bell: name",
    ]


def test_a_rented_space_shows_its_name_without_a_field(admin, db):
    rentables.create(db, rentables.ThingSpec(name="Theatre", type="space"))
    db.commit()
    space = db.scalar(select(Space).where(Space.slug == "theatre"))
    page = admin.get(f"/admin/places/spaces/{space.id}/edit").text
    assert "changed under Things to rent" in page
    assert 'name="name"' not in page
    r = post(
        admin,
        f"/admin/places/spaces/{space.id}",
        {"name": "Hacked", "camping_spots": "2", "parking_spots": "0"},
    )
    assert r.status_code == 303
    db.refresh(space)
    assert (space.name, space.camping_spots) == ("Theatre", 2)
    assert post(admin, f"/admin/places/spaces/{space.id}/archive").status_code == 409


def test_archive_restore_delete_are_logged(admin, db, school, bunk, bell):
    post(admin, f"/admin/places/beds/{bunk.id}/archive")
    post(admin, f"/admin/places/beds/{bunk.id}/restore")
    post(admin, f"/admin/places/spaces/{school.id}/archive")
    page = admin.get(f"/admin/places/tents/{bell.id}/delete").text
    assert "Delete Bell tent for good?" in page
    assert post(admin, f"/admin/places/tents/{bell.id}/delete").status_code == 303
    assert post(admin, f"/admin/places/beds/{bunk.id}/delete").status_code == 303
    summaries = [audit.summarize(e.kind, e.payload_json) for e in changes(db)]
    assert summaries == [
        "Archived the bed Bunk 1",
        "Restored the bed Bunk 1",
        "Archived the space School",
        "Deleted the tent Bell tent",
        "Deleted the bed Bunk 1",
    ]
    assert db.scalar(select(Tent)) is None
    assert db.scalar(select(Bed)) is None


def test_unknown_ids_and_members_tents_are_404(admin, db, school):
    nora = members.add_member(db, NORA, "Nora")
    db.flush()
    own = Tent(property_id=school.property_id, owner_id=nora.id, name="Dome", capacity=2)
    db.add(own)
    db.commit()
    for url in ("/admin/places/spaces/999/edit", "/admin/places/beds/999/edit",
                f"/admin/places/tents/{own.id}/edit"):  # fmt: skip
        assert admin.get(url).status_code == 404
    assert post(admin, f"/admin/places/tents/{own.id}/delete").status_code == 404
    assert db.get(Tent, own.id) is not None
