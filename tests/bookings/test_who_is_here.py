"""Who is here, and who is coming: the same answer on the calendar, the board, the
phone link and in chat, and each person sees only what they may:

| | Every member | The member, the board and admins |
|---|---|---|
| Who is there on which days, and how many people | yes | yes |
| Requests that are not confirmed | no | yes |
| Where someone sleeps, and the note | only places they offer to share | yes |

In a shared chat room the assistant gets only what every member may see, whoever asks.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

import pytest
from tests.conftest import INTERNAL_TOKEN, SERVER, calls, says, sign_in

from app.base import members
from app.bookings import bookings, places, presence
from app.bookings.bookings import Place, Stay
from app.calendar import phone_calendar

AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
DM = f"!dm:{SERVER}"
SHARED_ROOM = f"!everyone:{SERVER}"

# What only the member, the board and admins may see.
TOM_PLACE = "Single in School"
TOM_NOTE = "with the dog"
UMA = "Uma"
UMA_PLACE = "Bell tent on Meadow"
# What every member sees: Nora offers to share her bed.
NORA_PLACE = "Double in School"
NORA_NOTE = "room for one more"
PRIVATE = (TOM_PLACE, TOM_NOTE, UMA, UMA_PLACE)


def day(n: int) -> date:
    return datetime.now(UTC).date() + timedelta(days=n)


@pytest.fixture
def stays(db, log_signer):
    """Tom (confirmed, a bed and a note of his own), Nora (confirmed, a bed she shares)
    and Uma (a request), all from tomorrow; Cleo from the board confirmed the two."""
    school = places.create_space(db, places.SpaceSpec(name="School"))
    meadow = places.create_space(db, places.SpaceSpec(name="Meadow", camping_spots=3))
    single = places.create_bed(db, school, places.BedSpec(name="Single", capacity=1))
    double = places.create_bed(db, school, places.BedSpec(name="Double", capacity=2))
    bell = places.create_community_tent(
        db, places.TentSpec(name="Bell tent", capacity=4, spots_needed=2)
    )
    cleo = members.add_member(db, f"@cleo:{SERVER}", "Cleo", ("board",), signer=log_signer)
    tom = members.add_member(db, f"@tom:{SERVER}", "Tom", signer=log_signer)
    nora = members.add_member(db, f"@nora:{SERVER}", "Nora", signer=log_signer)
    uma = members.add_member(db, f"@uma:{SERVER}", UMA, signer=log_signer)
    made = {
        "tom": bookings.book(db, tom, Stay(day(1), day(4), (Place(1, bed=single),), TOM_NOTE)),
        "nora": bookings.book(
            db,
            nora,
            Stay(day(2), day(5), (Place(1, bed=double, open_to_share=True),), NORA_NOTE),
        ),
        "uma": bookings.book(db, uma, Stay(day(1), day(3), (Place(3, space=meadow, tent=bell),))),
        "uma_member": uma,
    }
    bookings.confirm(db, cleo, made["tom"])
    bookings.confirm(db, cleo, made["nora"])
    db.commit()
    return made


def signed_in(client, fake_matrix, db, log_signer, name, roles=()):
    user_id = f"@{name.lower()}:{SERVER}"
    if members.get_by_matrix_id(db, user_id) is None:
        members.add_member(db, user_id, name, roles, signer=log_signer)
        db.commit()
    fake_matrix.user_id = user_id
    assert sign_in(client, fake_matrix).status_code == 303
    return client


def pages(client) -> str:
    """The calendar's week and month, filtered to stays and not, and the board."""
    week = f"/calendar?view=week&day={day(2).isoformat()}"
    return "\n".join(client.get(url).text for url in (week, week + "&type=stays", "/calendar", "/"))


def ask(client, fake_model, sender: str, room: str, direct: bool, **args) -> str:
    fake_model.steps.clear()
    fake_model.take(calls("who_is_here", **args), says("Done."))
    r = client.post(
        "/internal/assistant",
        json={"sender": sender, "room_id": room, "text": "who is there?", "direct": direct},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    return fake_model.tool_results()[-1]


def strip_tags(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


# --- the web -------------------------------------------------------------------------


def test_a_member_sees_who_is_there_and_shared_places_only(
    client, fake_matrix, db, log_signer, stays
):
    signed_in(client, fake_matrix, db, log_signer, "Ida")
    seen = pages(client)
    assert "Tom" in seen
    assert "Nora" in seen
    assert NORA_PLACE in seen
    assert NORA_NOTE in seen
    for private in PRIVATE:
        assert private not in seen
    # Tom and Nora on day 2: 2 people; Uma's request doesn't count for others.
    assert "2 people here" in seen
    assert "asking" not in seen


def test_the_board_sees_requests_where_everyone_sleeps_and_the_notes(
    client, fake_matrix, db, log_signer, stays
):
    signed_in(client, fake_matrix, db, log_signer, "Bea", ("board",))
    seen = pages(client)
    for private in (*PRIVATE, NORA_PLACE, NORA_NOTE):
        assert private in seen
    assert "2 people here +3 asking" in seen


def test_a_member_sees_their_own_request(client, fake_matrix, db, log_signer, stays):
    signed_in(client, fake_matrix, db, log_signer, UMA)
    seen = pages(client)
    assert UMA_PLACE in seen
    assert TOM_PLACE not in seen
    assert TOM_NOTE not in seen


def test_the_board_page_shows_who_is_here_today_and_who_comes_next(
    client, fake_matrix, db, log_signer, stays
):
    signed_in(client, fake_matrix, db, log_signer, "Ida")
    board = strip_tags(client.get("/").text)
    assert "Here today" in board
    assert "Nobody has a stay booked for today." in board
    coming = board[board.index("Coming next") :]
    assert coming.index("Tom") < coming.index("Nora")  # Tom arrives first
    bookings.book(
        db,
        members.get_by_matrix_id(db, f"@ida:{SERVER}"),
        Stay(day(0), day(2), (Place(1, bed=stays["nora"].places[0].bed),)),
    )
    db.commit()
    board = strip_tags(client.get("/").text)
    # Ida sees her own request for today; it is not counted as being here.
    # Signing in takes the name from Matrix, here "ida".
    assert "ida, 1 person · arrives · asking for a place · double in school" in board.lower()


def test_the_calendar_has_a_filter_for_stays(client, fake_matrix, db, log_signer, stays):
    signed_in(client, fake_matrix, db, log_signer, "Ida")
    page = client.get("/calendar").text
    assert 'href="/calendar?view=month&day=' in page
    assert re.search(r'&type=stays" class="chip', page)
    only_vehicles = client.get(f"/calendar?view=week&day={day(2).isoformat()}&type=vehicle")
    assert "people here" not in only_vehicles.text


def test_nobody_on_a_day_without_stays(client, fake_matrix, db, log_signer, stays):
    signed_in(client, fake_matrix, db, log_signer, "Ida")
    later = client.get(f"/calendar?view=week&day={day(30).isoformat()}&type=stays").text
    assert "people here" not in later
    assert "Nobody here." in later


# --- the phone link ------------------------------------------------------------------


def test_the_phone_link_has_the_members_own_stays_as_all_day_entries(client, db, stays):
    raw = phone_calendar.create(db, stays["uma_member"])
    db.commit()
    feed = client.get(f"/calendar/ics/{raw}.ics").text.replace("\r\n ", "")
    uma = stays["uma"]
    assert f"UID:stay-{uma.id}@" in feed
    assert f"DTSTART;VALUE=DATE:{uma.arrives_on:%Y%m%d}" in feed
    # The day of leaving is included: DTEND is the day after it.
    assert f"DTEND;VALUE=DATE:{uma.leaves_on + timedelta(days=1):%Y%m%d}" in feed
    assert "Stay: Bell tent on Meadow (waiting for confirmation)" in feed
    for other in ("Tom", "Nora", TOM_PLACE, NORA_PLACE):
        assert other not in feed


def test_a_cancelled_stay_leaves_the_phone_link(client, db, stays):
    raw = phone_calendar.create(db, stays["uma_member"])
    bookings.cancel(db, stays["uma_member"], stays["uma"])
    db.commit()
    assert "stay-" not in client.get(f"/calendar/ics/{raw}.ics").text


# --- chat ----------------------------------------------------------------------------


def test_the_assistant_tells_a_member_what_every_member_may_see(
    client, db, stays, fake_model, log_signer
):
    members.add_member(db, f"@ida:{SERVER}", "Ida", signer=log_signer)
    db.commit()
    said = ask(client, fake_model, f"@ida:{SERVER}", DM, True)
    assert "Tom, 1 person" in said
    assert NORA_PLACE in said
    for private in PRIVATE:
        assert private not in said


def test_the_assistant_tells_the_board_everything_in_a_direct_chat(
    client, db, stays, fake_model, log_signer
):
    members.add_member(db, f"@bea:{SERVER}", "Bea", ("board",), signer=log_signer)
    db.commit()
    said = ask(client, fake_model, f"@bea:{SERVER}", DM, True)
    for private in PRIVATE:
        assert private in said


def test_in_a_shared_room_the_board_gets_only_what_every_member_may_see(
    client, db, stays, fake_model, log_signer
):
    members.add_member(db, f"@bea:{SERVER}", "Bea", ("board",), signer=log_signer)
    db.commit()
    said = ask(client, fake_model, f"@bea:{SERVER}", SHARED_ROOM, False)
    assert "Tom, 1 person" in said
    for private in PRIVATE:
        assert private not in said


def test_the_assistant_looks_up_other_days(client, db, stays, fake_model, log_signer):
    ida = members.add_member(db, f"@ida:{SERVER}", "Ida", signer=log_signer)
    tom = members.get_by_matrix_id(db, f"@tom:{SERVER}")
    cleo = members.get_by_matrix_id(db, f"@cleo:{SERVER}")
    single = stays["tom"].places[0].bed
    next_year = bookings.book(db, tom, Stay(day(365), day(368), (Place(1, bed=single),)))
    bookings.confirm(db, cleo, next_year)
    db.commit()
    a_year_ahead = day(366).isoformat()
    said = ask(client, fake_model, ida.matrix_user_id, DM, True, first=a_year_ahead)
    assert "Tom, 1 person" in said
    empty = (day(100).isoformat(), day(101).isoformat())
    said = ask(client, fake_model, ida.matrix_user_id, DM, True, first=empty[0], last=empty[1])
    assert said.startswith("Nobody has a stay booked")
    said = ask(client, fake_model, ida.matrix_user_id, DM, True, first="Friday", last="Friday")
    assert said.startswith("Stays from Friday 12 June to Friday 12 June")
    said = ask(client, fake_model, ida.matrix_user_id, DM, True, first="soon")
    assert "is not a day" in said


# --- the rules -----------------------------------------------------------------------


def test_a_stay_counts_on_the_day_of_leaving(db, stays):
    tom = stays["tom"]
    days = presence.by_day(db, day(0), day(6), None)
    with_tom = [d for d, found in days.items() if any(h.booking_id == tom.id for h in found)]
    assert with_tom == [day(1), day(2), day(3), day(4)]
