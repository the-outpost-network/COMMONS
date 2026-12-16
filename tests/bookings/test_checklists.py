"""The checklists for arriving and leaving.

Which points a member gets (limited to a space, a kind of place, or the last person
who leaves), ticking them off on the web and in chat and that only the member can,
the settings page with its decision-log entries, and the data download. Who may call
which route is in tests/test_authz_matrix.py.
"""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from sqlalchemy import select
from tests.conftest import INTERNAL_TOKEN, SERVER, calls, says, sign_in

from app.base import members
from app.base.models import DecisionLog, utcnow
from app.bookings import bookings, checklists, places, upkeep
from app.bookings.bookings import Place, Stay
from app.bookings.models import Booking, ChecklistTick

NORA = f"@nora:{SERVER}"
TOM = f"@tom:{SERVER}"
ADA = f"@ada:{SERVER}"
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}


@pytest.fixture
def people(db, log_signer):
    made = {
        "nora": members.add_member(db, NORA, "Nora", signer=log_signer),
        "tom": members.add_member(db, TOM, "Tom", signer=log_signer),
        "ada": members.add_member(db, ADA, "Ada", ("admin",), signer=log_signer),
    }
    db.commit()
    return made


@pytest.fixture
def where(db):
    """A school with a bed, a meadow, and the community's glamping tent."""
    school = places.create_space(db, places.SpaceSpec(name="School"))
    meadow = places.create_space(db, places.SpaceSpec(name="Meadow", camping_spots=4))
    made = {
        "school": school,
        "meadow": meadow,
        "bed": places.create_bed(db, school, places.BedSpec(name="Bunk", capacity=1)),
        "tent": places.create_community_tent(
            db, places.TentSpec(name="Glamping tent", capacity=2, spots_needed=1)
        ),
    }
    db.commit()
    return made


def point(db, checklist: str, text: str, only: str = ""):
    made = checklists.create(db, checklists.PointSpec(checklist=checklist, text=text, only=only))
    db.commit()
    return made


@pytest.fixture
def lists(db, where):
    """The leaving list of the Done-when of the issue, and one point for arriving."""
    return {
        "towels": point(db, "arriving", "Bring your own towels"),
        "trash": point(db, "leaving", "Empty the trash"),
        "tent": point(db, "leaving", "Clean and close the tent", "kind:our_tent"),
        "school": point(db, "leaving", "Vacuum the school", f"space:{where['school'].id}"),
        "lights": point(db, "leaving", "Switch everything off", "last"),
    }


def stay(db, member, place: Place, first: int = 0, nights: int = 2):
    start = bookings.today(db) + timedelta(days=first)
    booking = bookings.book(db, member, Stay(start, start + timedelta(days=nights), (place,)))
    db.commit()
    return booking


def in_tent(where) -> Place:
    return Place(1, tent=where["tent"], space=where["meadow"])


def nobody_else_here(db, member, booking) -> None:
    checklists.say_who_stays(db, member, booking, someone_stays=False)
    db.commit()


def texts(db, booking, checklist="leaving") -> list[str]:
    return [p.text for p in checklists.for_stay(db, booking, checklist)]


# --- who gets which points --------------------------------------------------------------


def test_the_tent_sleeper_cleans_the_tent_and_the_school_sleeper_the_school(
    db, people, where, lists
):
    tent = stay(db, people["nora"], in_tent(where))
    school = stay(db, people["tom"], Place(1, bed=where["bed"]))
    nobody_else_here(db, people["nora"], tent)
    nobody_else_here(db, people["tom"], school)
    assert texts(db, tent) == [
        "Empty the trash",
        "Clean and close the tent",
        "Switch everything off",
    ]
    assert texts(db, school) == ["Empty the trash", "Vacuum the school", "Switch everything off"]


def test_only_the_last_to_leave_switches_everything_off(db, people, where, lists):
    leaves_first = stay(db, people["nora"], in_tent(where), nights=2)
    stays_on = stay(db, people["tom"], Place(1, bed=where["bed"]), nights=5)
    nobody_else_here(db, people["nora"], leaves_first)  # wrong: Tom is booked
    nobody_else_here(db, people["tom"], stays_on)
    assert "Switch everything off" not in texts(db, leaves_first)
    assert "Switch everything off" in texts(db, stays_on)
    assert not checklists.is_last_to_leave(db, leaves_first)


def test_someone_who_already_left_does_not_count_as_staying(db, people, where, lists):
    nora = stay(db, people["nora"], in_tent(where), nights=2)
    tom = stay(db, people["tom"], Place(1, bed=where["bed"]), nights=5)
    tomorrow = bookings.today(db) + timedelta(days=1)
    bookings.leave(db, people["tom"], tom, tomorrow, now=utcnow() + timedelta(days=1))
    db.commit()
    assert checklists.is_last_to_leave(db, nora)


def test_a_cancelled_stay_does_not_count_as_staying(db, people, where, lists):
    nora = stay(db, people["nora"], in_tent(where), nights=2)
    tom = stay(db, people["tom"], Place(1, bed=where["bed"]), nights=5)
    bookings.cancel(db, people["tom"], tom)
    db.commit()
    assert checklists.is_last_to_leave(db, nora)


def test_commons_asks_before_it_calls_someone_the_last(db, people, where, lists):
    booking = stay(db, people["nora"], in_tent(where))
    assert checklists.asks_who_stays(db, booking)
    assert "Switch everything off" not in texts(db, booking)
    said = checklists.text_for_stay(db, booking, "leaving")
    assert "Ask whether anyone else is still on the property" in said
    nobody_else_here(db, people["nora"], booking)
    assert not checklists.asks_who_stays(db, booking)
    said = checklists.text_for_stay(db, booking, "leaving")
    assert "3. Switch everything off" in said
    assert "they said nobody else is here" in said
    assert "Ask whether" not in said


def test_someone_still_here_keeps_the_last_points_away(db, people, where, lists):
    booking = stay(db, people["nora"], in_tent(where))
    checklists.say_who_stays(db, people["nora"], booking, someone_stays=True)
    assert "Switch everything off" not in texts(db, booking)
    assert not checklists.asks_who_stays(db, booking)
    assert "They said someone else is still here" in checklists.text_for_stay(
        db, booking, "leaving"
    )
    checklists.say_who_stays(db, people["nora"], booking, someone_stays=None)
    assert checklists.asks_who_stays(db, booking)  # taken back: asked again


def test_no_question_when_someone_is_booked_after_or_there_is_no_last_point(
    db, people, where, lists
):
    leaves_first = stay(db, people["nora"], in_tent(where), nights=2)
    stay(db, people["tom"], Place(1, bed=where["bed"]), nights=5)
    assert not checklists.asks_who_stays(db, leaves_first)
    checklists.delete(db, lists["lights"])
    db.commit()
    alone = stay(db, people["ada"], Place(1, bed=where["bed"]), first=10)
    assert not checklists.asks_who_stays(db, alone)


def test_only_the_member_answers_for_their_stay(db, people, where, lists):
    booking = stay(db, people["nora"], in_tent(where))
    for other in (people["tom"], people["ada"]):
        with pytest.raises(bookings.NotAllowed):
            checklists.say_who_stays(db, other, booking, someone_stays=False)
    assert booking.someone_stays_on is None


def test_kinds_of_place(db, people, where):
    for kind in ("bed", "our_tent", "own_tent", "own_van"):
        point(db, "arriving", kind, f"kind:{kind}")
    in_bed = stay(db, people["nora"], Place(1, bed=where["bed"]))
    in_our_tent = stay(db, people["tom"], in_tent(where))
    assert texts(db, in_bed, "arriving") == ["bed"]
    assert texts(db, in_our_tent, "arriving") == ["our_tent"]


def test_an_unknown_limit_is_refused(db, where):
    for only in ("kind:castle", "space:9999", "space:x", "someone"):
        with pytest.raises(checklists.ChecklistError):
            checklists.create(db, checklists.PointSpec(checklist="leaving", text="x", only=only))
        db.rollback()


def test_moving_a_point_changes_the_order(db, where, lists):
    assert checklists.move(db, lists["lights"], up=True)
    assert [p.text for p in checklists.points(db, "leaving")] == [
        "Empty the trash", "Clean and close the tent", "Switch everything off", "Vacuum the school",
    ]  # fmt: skip
    assert not checklists.move(db, lists["trash"], up=True)


# --- ticking off --------------------------------------------------------------------------


def test_ticks_belong_to_the_stay_and_can_be_undone(db, people, where, lists):
    booking = stay(db, people["nora"], in_tent(where))
    checklists.tick(db, people["nora"], booking, [lists["trash"].id])
    checklists.tick(db, people["nora"], booking, [lists["trash"].id])
    db.commit()
    assert [p.ticked for p in checklists.for_stay(db, booking, "leaving")] == [True, False]
    checklists.tick(db, people["nora"], booking, [lists["trash"].id], undo=True)
    db.commit()
    assert not any(p.ticked for p in checklists.for_stay(db, booking, "leaving"))


def test_nobody_else_ticks_a_members_points(db, people, where, lists):
    booking = stay(db, people["nora"], in_tent(where))
    for other in (people["tom"], people["ada"]):
        with pytest.raises(bookings.NotAllowed):
            checklists.tick(db, other, booking, [lists["trash"].id])
    assert db.scalar(select(ChecklistTick)) is None


def test_deleting_a_point_removes_its_ticks(db, people, where, lists):
    booking = stay(db, people["nora"], in_tent(where))
    checklists.tick(db, people["nora"], booking, [lists["trash"].id])
    checklists.delete(db, lists["trash"])
    db.commit()
    assert db.scalar(select(ChecklistTick)) is None


def test_the_ticks_are_in_the_members_data_download(db, people, where, lists):
    booking = stay(db, people["nora"], in_tent(where))
    checklists.tick(db, people["nora"], booking, [lists["trash"].id])
    db.commit()
    ticks = upkeep.export(db, people["nora"])["checklist_ticks"]
    assert [(t["booking"], t["checklist"], t["point"]) for t in ticks] == [
        (booking.id, "leaving", "Empty the trash")
    ]
    assert upkeep.export(db, people["tom"])["checklist_ticks"] == []


# --- in chat ----------------------------------------------------------------------------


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


def test_in_chat_the_member_sees_and_ticks_off_their_list(
    client, db, people, where, lists, fake_model
):
    booking = stay(db, people["nora"], in_tent(where))
    said = told(client, fake_model, "checklist", which="leaving")
    assert said.splitlines()[:3] == [
        "The checklist for leaving:", "1. Empty the trash", "2. Clean and close the tent",
    ]  # fmt: skip
    assert "Vacuum the school" not in said
    said = told(client, fake_model, "tick_off", which="leaving", points="1, 2")
    assert said == "Ticked off: Empty the trash; Clean and close the tent."
    db.expire_all()
    assert [p.ticked for p in checklists.for_stay(db, booking, "leaving")] == [True, True]
    said = told(client, fake_model, "tick_off", which="leaving", points="7")
    assert said == "There is no point 7 on that checklist."
    said = told(client, fake_model, "tick_off", which="leaving", points="2", undo=True)
    assert said == "No longer ticked off: Clean and close the tent."


def test_in_chat_the_member_answers_who_is_still_here(client, db, people, where, lists, fake_model):
    booking = stay(db, people["nora"], in_tent(where))
    said = told(client, fake_model, "checklist", which="leaving")
    assert "Ask whether anyone else is still on the property" in said
    said = told(client, fake_model, "who_stays", someone_stays=False)
    assert said.startswith("Written down: nobody else is on the property.")
    assert "3. Switch everything off" in said
    db.expire_all()
    assert db.get(Booking, booking.id).someone_stays_on is False


def test_in_chat_the_list_name_is_one_of_the_two(client, db, people, where, lists, fake_model):
    stay(db, people["nora"], in_tent(where))
    told(client, fake_model, "checklist", which="leaving")
    which = fake_model.schemas["checklist"]["parameters"]["properties"]["which"]
    assert which["enum"] == ["arriving", "leaving"]


def test_in_chat_without_a_stay_there_is_no_list(client, db, people, where, lists, fake_model):
    assert told(client, fake_model, "checklist", which="leaving") == "You have no stays booked."


# --- on the bookings page ---------------------------------------------------------------


def csrf(client) -> str:
    return re.search(r'name="csrf_token" value="([0-9a-f]+)"', client.get("/").text).group(1)


def signed_in(client, fake_matrix, who: str):
    fake_matrix.user_id = who
    assert sign_in(client, fake_matrix).status_code == 303
    client.token = csrf(client)
    return client


def test_the_bookings_page_shows_the_arriving_list_and_ticks_it(
    client, fake_matrix, db, people, where, lists
):
    booking = stay(db, people["nora"], in_tent(where), first=2)
    signed_in(client, fake_matrix, NORA)
    page = client.get("/bookings").text
    assert "When you arrive" in page
    assert "Bring your own towels" in page
    assert "Before you leave" not in page
    r = client.post(
        f"/bookings/{booking.id}/checklist/{lists['towels'].id}",
        data={"csrf_token": client.token},
        follow_redirects=False,
    )
    assert (r.status_code, r.headers["location"]) == (303, "/bookings#checklist")
    assert 'aria-pressed="true"' in client.get("/bookings").text


def test_the_leaving_list_shows_once_the_stay_has_begun(
    client, fake_matrix, db, people, where, lists
):
    booking = stay(db, people["nora"], in_tent(where), first=0)
    bookings.arrive(db, people["nora"], booking, bookings.today(db))
    db.commit()
    signed_in(client, fake_matrix, NORA)
    page = client.get("/bookings").text
    assert "Before you leave" in page
    assert "Clean and close the tent" in page
    assert "When you arrive" not in page
    assert "Vacuum the school" not in page


def test_on_the_web_the_leaving_list_asks_who_is_still_here(
    client, fake_matrix, db, people, where, lists
):
    booking = stay(db, people["nora"], in_tent(where), first=0)
    signed_in(client, fake_matrix, NORA)
    page = client.get("/bookings").text
    assert "Is anyone else still on the property?" in page
    assert "Switch everything off" not in page
    r = post(client, f"/bookings/{booking.id}/who-stays", {"someone_stays": "no"})
    assert (r.status_code, r.headers["location"]) == (303, "/bookings#checklist")
    page = client.get("/bookings").text
    assert "Switch everything off" in page
    assert "Is anyone else still on the property?" not in page
    post(client, f"/bookings/{booking.id}/who-stays", {"someone_stays": ""})  # change it
    post(client, f"/bookings/{booking.id}/who-stays", {"someone_stays": "yes"})
    page = client.get("/bookings").text
    assert "Switch everything off" not in page
    assert "You said someone else is still here" in page
    assert (
        post(client, f"/bookings/{booking.id}/who-stays", {"someone_stays": "x"}).status_code == 400
    )


def test_someone_else_cannot_answer_for_a_member(client, fake_matrix, db, people, where, lists):
    booking = stay(db, people["nora"], in_tent(where))
    signed_in(client, fake_matrix, TOM)
    r = post(client, f"/bookings/{booking.id}/who-stays", {"someone_stays": "no"})
    assert r.status_code == 403
    db.expire_all()
    assert db.get(Booking, booking.id).someone_stays_on is None


def test_someone_else_cannot_tick_a_members_point(client, fake_matrix, db, people, where, lists):
    booking = stay(db, people["nora"], in_tent(where))
    signed_in(client, fake_matrix, TOM)
    r = client.post(
        f"/bookings/{booking.id}/checklist/{lists['trash'].id}",
        data={"csrf_token": client.token},
        follow_redirects=False,
    )
    assert r.status_code == 403
    assert db.scalar(select(ChecklistTick)) is None


# --- the settings page ------------------------------------------------------------------


def changes(db) -> list[DecisionLog]:
    db.expire_all()
    q = select(DecisionLog).where(DecisionLog.kind == "config.changed").order_by(DecisionLog.seq)
    return [e for e in db.scalars(q) if e.payload_json["key"].startswith("checklist.")]


def post(client, url, data=None):
    return client.post(
        url, data={**(data or {}), "csrf_token": client.token}, follow_redirects=False
    )


def test_an_admin_writes_changes_moves_and_deletes_points_all_logged(
    client, fake_matrix, db, people, where
):
    admin = signed_in(client, fake_matrix, ADA)
    r = post(admin, "/admin/checklists", {"checklist": "leaving", "text": "Close the gate"})
    assert r.headers["location"] == "/admin/checklists?done=added"
    only = f"space:{where['school'].id}"
    post(admin, "/admin/checklists", {"checklist": "leaving", "text": "Vacuum", "only": only})
    gate, vacuum = checklists.points(db, "leaving")
    page = admin.get("/admin/checklists").text
    assert "Close the gate" in page
    assert "Only who slept in or on School" in page

    r = post(admin, f"/admin/checklists/{gate.id}/edit", {"text": "Lock the gate", "only": "last"})
    assert r.headers["location"] == "/admin/checklists?done=changed"
    post(admin, f"/admin/checklists/{vacuum.id}/up")
    post(admin, f"/admin/checklists/{gate.id}/delete")
    db.expire_all()
    assert [p.text for p in checklists.points(db)] == ["Vacuum"]

    logged = [(e.payload_json["old"], e.payload_json["new"]) for e in changes(db)]
    assert logged[0] == (None, {"checklist": "leaving", "text": "Close the gate", "position": 1,
                                "only": ""})  # fmt: skip
    assert logged[2][1]["text"] == "Lock the gate"
    assert logged[2][1]["only"] == "last"
    assert logged[-1][1] is None
    assert all(e.actor_user_id == people["ada"].id for e in changes(db))


def test_a_point_without_words_or_with_an_unknown_limit_is_refused(
    client, fake_matrix, db, people, where
):
    admin = signed_in(client, fake_matrix, ADA)
    r = post(admin, "/admin/checklists", {"checklist": "leaving", "text": "  "})
    assert r.status_code == 422
    r = post(admin, "/admin/checklists", {"checklist": "leaving", "text": "x", "only": "kind:x"})
    assert r.status_code == 422
    assert "choose who this point is for" in r.text
    r = post(admin, "/admin/checklists", {"checklist": "packing", "text": "x"})
    assert r.status_code == 422
    assert checklists.points(db) == []
    assert changes(db) == []


def test_a_member_does_not_see_the_settings_page(client, fake_matrix, db, people):
    signed_in(client, fake_matrix, NORA)
    assert "/admin/checklists" not in client.get("/").text
    assert client.get("/admin/checklists").status_code == 403


def test_point_words_are_escaped(client, fake_matrix, db, people, where):
    point(db, "leaving", "<script>alert(1)</script>")
    page = signed_in(client, fake_matrix, ADA).get("/admin/checklists").text
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page
