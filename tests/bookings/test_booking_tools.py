"""The booking tools in the chat: what the model can do and see, always as the member.

The model gives days as YYYY-MM-DD and the place in the member's words; code reads
them and books through the same rules as the web. What the real model makes of
whole chats is in conversations.yaml.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select
from tests.conftest import INTERNAL_TOKEN, SERVER, calls, says

from app.base import members
from app.bookings import bookings, places
from app.bookings.bookings import Place, Stay
from app.bookings.models import Booking, Tent, Van
from app.i18n import en
from app.rentals import rentables
from app.rentals.models import Rental

NORA = f"@nora:{SERVER}"
ROOM = f"!dm:{SERVER}"
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}


def day(n: int) -> date:
    return datetime.now(UTC).date() + timedelta(days=n)


@pytest.fixture
def site(db, log_signer):
    """The guest room with two single beds, a meadow for tents and vans, the bell
    tent, Bea on the board, and the community's van to rent."""
    guest = places.create_space(db, places.SpaceSpec(name="Guest room"))
    meadow = places.create_space(
        db, places.SpaceSpec(name="Meadow", camping_spots=4, parking_spots=2)
    )
    made = {
        "guest": guest,
        "meadow": meadow,
        "one": places.create_bed(db, guest, places.BedSpec(name="Single bed 1", capacity=1)),
        "two": places.create_bed(db, guest, places.BedSpec(name="Single bed 2", capacity=1)),
        "bell": places.create_community_tent(
            db, places.TentSpec(name="Bell tent", capacity=4, spots_needed=2)
        ),
    }
    members.add_member(db, f"@bea:{SERVER}", "Bea", ("board",), signer=log_signer)
    rentables.create(db, rentables.ThingSpec(name="Van", type="vehicle"))
    db.commit()
    return made


def use(client, fake_model, tool: str, **args) -> str:
    """The model calls `tool` once for Nora; what the tool told the model."""
    fake_model.steps.clear()
    fake_model.take(calls(tool, **args), says("Done."))
    r = client.post(
        "/internal/assistant", json={"sender": NORA, "room_id": ROOM, "text": "…"}, headers=AUTH
    )
    assert r.status_code == 200, r.text
    return fake_model.tool_results()[-1]


def stay(client, fake_model, **args) -> str:
    """The stay planned in one message and booked after the member's yes in the next."""
    planned = use(client, fake_model, "plan_stay", **args)
    if not planned.startswith("Not booked yet"):
        return planned
    return use(client, fake_model, "book_stay")


def booked(db) -> list[Booking]:
    db.expire_all()
    return list(db.scalars(select(Booking).order_by(Booking.id)))


def test_the_tools_are_offered_once_there_are_places(client, db, nora, fake_model):
    fake_model.take(says("Hi"))
    client.post(
        "/internal/assistant", json={"sender": NORA, "room_id": ROOM, "text": "hi"}, headers=AUTH
    )
    assert "plan_stay" not in fake_model.tools[-1]
    places.create_space(db, places.SpaceSpec(name="Meadow", camping_spots=2))
    db.commit()
    fake_model.take(says("Hi"))
    client.post(
        "/internal/assistant", json={"sender": NORA, "room_id": ROOM, "text": "hi"}, headers=AUTH
    )
    stays = {"my_stays", "free_places", "plan_stay", "book_stay", "change_stay", "cancel_stay"}
    assert stays <= set(fake_model.tools[-1])


def test_coming_with_ones_own_tent_books_it_and_keeps_it(client, db, nora, site, fake_model):
    said = stay(client, fake_model, arrive=str(day(3)), leave=str(day(10)),
               people=2, place="my own tent", note="with my friend Jo")  # fmt: skip
    assert said.startswith("Booked: #")
    assert "(7 nights), 2 people, My tent on Meadow. Waiting for confirmation." in said
    assert "It is a request until Bea confirms it" in said
    (b,) = booked(db)
    (place,) = b.places
    assert (b.user_id, b.note, place.tent.owner_id, place.tent.capacity) == (
        nora.id,
        "with my friend Jo",
        nora.id,
        2,
    )
    # Next time the same tent is used, not a second one.
    bookings.cancel(db, nora, b)
    db.commit()
    stay(client, fake_model, arrive=str(day(20)), leave=str(day(22)), people=1,
        place="our tent")  # fmt: skip
    assert len(list(db.scalars(select(Tent).where(Tent.owner_id == nora.id)))) == 1


def test_a_note_of_none_is_no_note(client, db, nora, site, fake_model):
    stay(client, fake_model, arrive=str(day(3)), leave=str(day(4)), people=1,
        place="Single bed 1", note="None")  # fmt: skip
    assert booked(db)[0].note is None


def test_coming_with_ones_van_never_rents_the_communitys(client, db, nora, site, fake_model):
    said = stay(client, fake_model, arrive=str(day(3)), leave=str(day(5)),
               people=1, place="with my van")  # fmt: skip
    assert "My van on Meadow" in said
    assert db.scalars(select(Van)).one().owner_id == nora.id
    assert list(db.scalars(select(Rental))) == []


def test_two_in_the_guest_room_take_both_single_beds(client, db, nora, site, fake_model):
    said = stay(client, fake_model, arrive=str(day(3)), leave=str(day(4)),
               people=2, place="the guest room")  # fmt: skip
    assert "Single bed 1 in Guest room, Single bed 2 in Guest room" in said
    assert sorted(p.bed.name for p in booked(db)[0].places) == ["Single bed 1", "Single bed 2"]


def test_without_a_place_nothing_is_booked_and_what_is_free_is_said(
    client, db, nora, site, fake_model
):
    said = stay(client, fake_model, arrive=str(day(3)), leave=str(day(4)),
               people=1, place="")  # fmt: skip
    assert said.startswith("Nothing booked yet: where do you want to sleep?")
    assert "- Single bed 1 in Guest room" in said
    assert "- Bell tent, one of our tents, on Meadow" in said
    assert "You can also bring your own tent or van." in said
    assert booked(db) == []


def test_words_that_fit_several_places_are_asked_about(client, db, nora, site, fake_model):
    said = stay(client, fake_model, arrive=str(day(3)), leave=str(day(4)),
               people=1, place="a single bed")  # fmt: skip
    assert said.startswith("Nothing booked yet: which of these do you mean?")
    assert "Single bed 1" in said
    assert "Single bed 2" in said
    assert booked(db) == []


def test_a_taken_place_says_what_is_free_and_the_nearest_days(
    client, db, nora, site, fake_model, log_signer
):
    tom = members.add_member(db, f"@tom:{SERVER}", "Tom", signer=log_signer)
    bookings.book(db, tom, Stay(day(3), day(8), (Place(2, space=site["meadow"],
                  tent=site["bell"], open_to_share=True),)))  # fmt: skip
    db.commit()
    said = stay(client, fake_model, arrive=str(day(4)), leave=str(day(6)),
               people=3, place="bell tent")  # fmt: skip
    assert "Nothing booked: “bell tent” is not free for those days." in said
    assert "Nothing is free for 3 people on every night" in said
    assert "The nearest free days: arriving" in said
    assert "Tom offers to share Bell tent, with room for 2 more" in said


def test_free_places_and_bad_days(client, db, nora, site, fake_model):
    said = use(client, fake_model, "free_places", arrive=str(day(3)), leave=str(day(5)), people=1)
    assert said.startswith("Free for 1 person on every night, arriving")
    assert "(2 nights)" in said
    assert "not a day" in use(client, fake_model, "free_places", arrive="next friday",
                              leave=str(day(5)))  # fmt: skip
    # A stay begun already can't be booked; one over already is next year's.
    assert "already over" in use(client, fake_model, "free_places", arrive=str(day(-1)),
                                 leave=str(day(2)))  # fmt: skip
    next_year = use(client, fake_model, "free_places", arrive=str(day(-3)), leave=str(day(-1)))
    assert f"{day(-3).year + 1}" in next_year
    assert "after the day of arriving" in use(
        client, fake_model, "free_places", arrive=str(day(5)), leave=str(day(5))
    )


def test_my_bookings_change_and_cancel(client, db, nora, site, fake_model):
    assert use(client, fake_model, "my_stays") == "You have no stays booked."
    b = bookings.book(db, nora, Stay(day(3), day(6), (Place(1, bed=site["one"]),)))
    b.confirmed_at = b.created_at
    db.commit()
    assert f"#{b.id}: arriving" in use(client, fake_model, "my_stays")
    # Leaving earlier keeps the place and the confirmation.
    said = use(client, fake_model, "change_stay", leave=str(day(5)))
    assert said.startswith(f"Changed: #{b.id}")
    assert "Confirmed" in said
    assert "request" not in said
    # Coming earlier needs a new confirmation.
    said = use(client, fake_model, "change_stay", booking=f"#{b.id}", arrive=str(day(2)))
    assert "It is a request until Bea confirms it" in said
    assert booked(db)[0].arrives_on == day(2)
    said = use(client, fake_model, "cancel_stay")
    assert said.startswith("Cancelled the stay arriving")
    assert booked(db)[0].cancelled_at is not None


def test_with_several_stays_it_asks_which(client, db, nora, site, fake_model):
    for first in (3, 20):
        bookings.book(db, nora, Stay(day(first), day(first + 2), (Place(1, bed=site["one"]),)))
    db.commit()
    said = use(client, fake_model, "cancel_stay")
    assert said.startswith("Which stay?")
    assert all(b.cancelled_at is None for b in booked(db))
    assert use(client, fake_model, "cancel_stay", booking="#999").startswith("Which stay?")


def test_a_changed_place_must_be_free(client, db, nora, site, fake_model, log_signer):
    bookings.book(db, nora, Stay(day(3), day(5), (Place(1, bed=site["one"]),)))
    tom = members.add_member(db, f"@tom:{SERVER}", "Tom", signer=log_signer)
    bookings.book(db, tom, Stay(day(3), day(5), (Place(1, bed=site["two"]),)))
    db.commit()
    said = use(client, fake_model, "change_stay", place="Single bed 2")
    assert said.startswith("Nothing booked: “Single bed 2” is not free")
    assert [p.bed.name for p in booked(db)[0].places] == ["Single bed 1"]


# --- planned first, booked after the member's yes --------------------------------------


def test_a_plan_books_nothing_and_says_what_it_would_be(client, db, nora, site, fake_model):
    said = use(client, fake_model, "plan_stay", arrive=str(day(3)), leave=str(day(6)),
               place="Single bed 1")  # fmt: skip
    assert said.startswith("Not booked yet: arriving")
    assert "(3 nights), 1 person, Single bed 1 in Guest room." in said
    assert booked(db) == []


def test_a_plan_is_never_booked_in_the_message_that_made_it(client, db, nora, site, fake_model):
    """However wrong the model reads a message, nothing is booked before the member has
    seen it."""
    fake_model.steps.clear()
    fake_model.take(
        calls("plan_stay", arrive=str(day(3)), leave=str(day(6)), place="my own tent"),
        calls("book_stay"),
        says("Done."),
    )
    client.post(
        "/internal/assistant", json={"sender": NORA, "room_id": ROOM, "text": "…"}, headers=AUTH
    )
    assert fake_model.tool_results()[-1] == en.CHAT_BOOK_NOT_SEEN
    assert booked(db) == []
    # Planning with "my own tent" adds no tent until the stay is booked.
    assert db.scalars(select(Tent).where(Tent.owner_id.is_not(None))).all() == []


def test_book_stay_without_a_plan_books_nothing(client, db, nora, site, fake_model):
    assert use(client, fake_model, "book_stay") == en.CHAT_BOOK_NO_PLAN
    assert booked(db) == []


def test_a_place_taken_since_the_plan_is_not_booked(client, db, nora, site, fake_model):
    use(client, fake_model, "plan_stay", arrive=str(day(3)), leave=str(day(6)),
        place="Single bed 1")  # fmt: skip
    bea = members.get_by_matrix_id(db, f"@bea:{SERVER}")
    bookings.book(db, bea, Stay(day(3), day(6), (Place(1, bed=site["one"]),)))
    db.commit()
    said = use(client, fake_model, "book_stay")
    assert said.startswith("Nothing booked")
    assert [b.user_id for b in booked(db)] == [bea.id]
