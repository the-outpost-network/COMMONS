"""The Events pages: the list, one tap to answer, the form, the page of one event, and
the board. Who may call which route is in tests/test_authz_matrix.py; here, what each
person sees and can do.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

import pytest
from tests.conftest import SERVER, sign_in

from app.base import community, members
from app.base.models import Space, utcnow
from app.events import events
from app.events.events import EventSpec
from app.events.models import Event

NORA, TOM, BEA = (f"@{n}:{SERVER}" for n in ("nora", "tom", "bea"))


@pytest.fixture
def people(db, log_signer):
    made = {
        "nora": members.add_member(db, NORA, "Nora", signer=log_signer),
        "tom": members.add_member(db, TOM, "Tom", signer=log_signer),
        "bea": members.add_member(db, BEA, "Bea", ("board",), signer=log_signer),
    }
    db.add(Space(property_id=community.main_property(db).id, slug="theatre", name="Theatre"))
    db.commit()
    return made


def theatre(db) -> int:
    return next(s.id for s in events.open_spaces(db) if s.name == "Theatre")


def in_days(db, days: int, hour: int = 20) -> datetime:
    day = utcnow().astimezone(community.timezone(db)) + timedelta(days=days)
    return day.replace(hour=hour, minute=0, second=0, microsecond=0)


def typed(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M")


def film(db, host, days: int = 2, **kw) -> Event:
    given = {"title": "Film night", "starts_at": in_days(db, days), "space_id": theatre(db), **kw}
    event = events.create(db, host, EventSpec(**given))
    db.commit()
    return event


def signed_in(client, fake_matrix, who: str):
    client.cookies.clear()
    fake_matrix.user_id = who
    assert sign_in(client, fake_matrix).status_code == 303
    page = client.get("/events").text
    client.token = re.search(r'name="csrf_token" value="([0-9a-f]+)"', page).group(1)
    return client


def post(client, url, data=None):
    return client.post(
        url, data={**(data or {}), "csrf_token": client.token}, follow_redirects=False
    )


def section(page: str, heading: str) -> str:
    start = page.index(f">{heading}</h2>")
    return page[start : page.find("</section>", start)]


def test_done_when_one_creates_another_says_yes_plus_one_and_both_see_three(
    client, fake_matrix, db, people
):
    signed_in(client, fake_matrix, NORA)
    start = in_days(db, 3)
    r = post(client, "/events", {"title": "Film night", "start": typed(start),
                                 "space": str(theatre(db)), "guests_allowed": "yes"})  # fmt: skip
    assert r.status_code == 303
    event = db.query(Event).one()
    assert (event.host_id, event.starts_at) == (people["nora"].id, start)
    assert r.headers["location"] == f"/events/{event.id}"

    signed_in(client, fake_matrix, TOM)
    page = client.get(f"/events/{event.id}").text
    assert "Are you coming?" in page
    r = post(client, f"/events/{event.id}/answer", {"answer": "yes", "guests": "1"})
    assert r.status_code == 303
    for who in (TOM, NORA):
        signed_in(client, fake_matrix, who)
        assert "3 people coming" in section(client.get("/events").text, "Coming up")
        assert "tom +1" in client.get(f"/events/{event.id}").text.lower()


def test_a_taken_space_is_said_at_the_space_and_what_was_typed_stays(
    client, fake_matrix, db, people
):
    film(db, people["nora"], days=3)
    signed_in(client, fake_matrix, TOM)
    typed_in = {"title": "Choir", "start": typed(in_days(db, 3, 21)), "space": str(theatre(db))}
    r = post(client, "/events", typed_in)
    assert r.status_code == 400
    assert re.search(r'id="e-space"[^>]*>Theatre is taken then: “Film night”', r.text)
    assert "20:00\u201322:00, hosted by Nora" in r.text
    assert 'value="Choir"' in r.text
    r = post(client, "/events", {**typed_in, "start": typed(in_days(db, 3, 22))})
    assert r.status_code == 303


def test_moving_it_to_a_taken_time_changes_nothing(client, fake_matrix, db, people):
    film(db, people["nora"], days=3)
    choir = film(db, people["tom"], days=4, title="Choir")
    signed_in(client, fake_matrix, TOM)
    there = {"title": "Choir", "space": str(theatre(db))}
    r = post(client, f"/events/{choir.id}", {**there, "start": typed(in_days(db, 3))})
    assert r.status_code == 400
    assert "Theatre is taken then" in r.text
    db.expire_all()
    assert db.get(Event, choir.id).starts_at == in_days(db, 4)


def test_without_an_end_the_page_says_until_when_the_space_is_reserved(
    client, fake_matrix, db, people
):
    open_end = film(db, people["nora"], days=3)
    ends = film(db, people["nora"], days=4, ends_at=in_days(db, 4, 23))
    signed_in(client, fake_matrix, TOM)
    assert "reserved for 2 hours" in client.get("/events/new").text
    assert "Theatre is reserved until 22:00." in client.get(f"/events/{open_end.id}").text
    assert "is reserved until" not in client.get(f"/events/{ends.id}").text


def test_the_list_shows_time_place_host_and_my_answer_coming_before_past(
    client, fake_matrix, db, people
):
    film(db, people["nora"], days=5, title="Later")
    soon = film(db, people["nora"], days=1, title="Sooner")
    old = film(db, people["nora"], days=3, title="Long ago")
    began, ended = in_days(db, -9), in_days(db, -9, 22)
    old.starts_at, old.ends_at, old.space_until = began, ended, ended
    off = film(db, people["nora"], days=2, title="Called off")
    events.cancel(db, people["nora"], off, "Rain")
    events.answer(db, people["tom"], soon, "maybe")
    db.commit()
    signed_in(client, fake_matrix, TOM)
    page = client.get("/events").text
    ahead = section(page, "Coming up")
    assert ahead.index("Sooner") < ahead.index("Called off") < ahead.index("Later")
    assert "cancelled" in ahead
    for shown in ("20:00", "Theatre", "Host: Nora"):
        assert shown in ahead
    assert re.search(r'value="maybe" aria-pressed="true"', ahead)
    assert "Long ago" not in ahead
    past = section(page, "Past events")
    assert "Long ago" in past
    assert "<button" not in past


def test_one_tap_on_the_list_or_the_board_keeps_the_guests_and_goes_back(
    client, fake_matrix, db, people
):
    event = film(db, people["nora"])
    events.answer(db, people["tom"], event, "yes", 2)
    db.commit()
    signed_in(client, fake_matrix, TOM)
    r = post(client, f"/events/{event.id}/answer", {"answer": "yes", "back": "list"})
    assert r.headers["location"] == "/events"
    r = post(client, f"/events/{event.id}/answer", {"answer": "yes", "back": "board"})
    assert r.headers["location"] == "/#events"
    r = post(client, f"/events/{event.id}/answer", {"answer": "yes", "back": "//evil.test"})
    assert r.headers["location"] == f"/events/{event.id}"
    db.expire_all()
    assert events.headcount(db.get(Event, event.id)) == 4


def test_a_full_event_says_so(client, fake_matrix, db, people):
    event = film(db, people["nora"], max_people=1)
    signed_in(client, fake_matrix, TOM)
    r = post(client, f"/events/{event.id}/answer", {"answer": "yes"})
    assert r.status_code == 409
    assert "This event is full." in r.text
    r = post(client, f"/events/{event.id}/answer", {"answer": "yes", "guests": "two"})
    assert r.status_code == 409
    assert "whole number" in r.text


def test_what_is_missing_is_said_and_what_was_typed_stays(client, fake_matrix, db, people):
    signed_in(client, fake_matrix, NORA)
    r = post(client, "/events", {"agenda": "Bring cake"})
    assert r.status_code == 400
    for said in ("what it is.", "Say when it starts.", "Say where it is", "Bring cake"):
        assert said in r.text
    r = post(client, "/events", {"title": "Film", "start": "tomorrow", "space": "x",
                                 "max_people": "many", "role": "x"})  # fmt: skip
    assert r.status_code == 400
    assert "Choose the space from the list." in r.text
    assert re.search(r'<details class="more" open', r.text)  # the error is not hidden
    r = post(client, "/events", {"title": "Film", "start": typed(in_days(db, 1)),
                                 "call_link": "javascript:alert(1)"})  # fmt: skip
    assert r.status_code == 400
    assert "starting with https://" in r.text
    assert db.query(Event).count() == 0


def test_a_board_meeting_is_seen_by_all_and_answered_by_the_board(client, fake_matrix, db, people):
    board = members.role_by_slug(db, "board")
    signed_in(client, fake_matrix, BEA)
    r = post(client, "/events", {"title": "Board meeting", "start": typed(in_days(db, 2)),
                                 "space": str(theatre(db)), "role": str(board.id)})  # fmt: skip
    url = r.headers["location"]
    signed_in(client, fake_matrix, TOM)
    page = client.get(url).text
    assert "Invited: " in page
    assert "for other people" in page
    assert 'name="answer"' not in page
    assert post(client, f"{url}/answer", {"answer": "yes"}).status_code == 403


def test_the_host_changes_and_cancels_and_others_are_not_offered_it(
    client, fake_matrix, db, people
):
    event = film(db, people["nora"], agenda="Popcorn", user_ids=frozenset({people["tom"].id}))
    signed_in(client, fake_matrix, TOM)
    page = client.get(f"/events/{event.id}").text
    assert "Change the event" not in page
    assert "Cancel the event" not in page
    signed_in(client, fake_matrix, NORA)
    page = client.get(f"/events/{event.id}").text
    assert re.search(rf'name="person" value="{people["tom"].id}" checked', page)
    form = {"title": "Quiz night", "start": typed(in_days(db, 4)), "space": str(theatre(db))}
    assert post(client, f"/events/{event.id}", form).status_code == 303
    r = post(client, f"/events/{event.id}", {**form, "end": typed(in_days(db, 1))})
    assert r.status_code == 400
    assert "end after it starts" in r.text
    db.expire_all()
    event = db.get(Event, event.id)
    assert (event.title, event.agenda, event.invites, event.guests_allowed) == (
        "Quiz night", None, [], False,
    )  # fmt: skip
    r = post(client, f"/events/{event.id}/cancel", {"reason": " "})
    assert r.status_code == 409
    assert post(client, f"/events/{event.id}/cancel", {"reason": "Rain"}).status_code == 303
    page = client.get(f"/events/{event.id}").text
    assert "Cancelled by Nora: Rain" in page
    assert "Change the event" not in page


def test_saving_the_untouched_form_changes_nothing(client, fake_matrix, db, people):
    event = film(db, people["nora"])
    start = event.starts_at + timedelta(seconds=30)
    event.starts_at = start
    db.commit()
    signed_in(client, fake_matrix, NORA)
    form = {"title": "Film night", "start": typed(in_days(db, 2)), "space": str(theatre(db)),
            "guests_allowed": "yes"}  # fmt: skip
    assert post(client, f"/events/{event.id}", form).status_code == 303
    db.expire_all()
    assert db.get(Event, event.id).starts_at == start


def test_what_members_write_is_shown_as_text(client, fake_matrix, db, people):
    event = film(db, people["nora"], title="<b>Hi</b>", agenda="<script>x</script>")
    signed_in(client, fake_matrix, TOM)
    for url in ("/", "/events", f"/events/{event.id}"):
        page = client.get(url).text
        assert "<b>Hi</b>" not in page
        assert "<script>x" not in page


def test_the_board_shows_the_next_event_and_my_answer(client, fake_matrix, db, people):
    signed_in(client, fake_matrix, TOM)
    assert "Nothing is planned yet." in client.get("/").text
    film(db, people["nora"], days=4, title="Later")
    soon = film(db, people["nora"], days=1, title="Sooner")
    events.answer(db, people["tom"], soon, "no")
    db.commit()
    board = section(client.get("/").text, "Next event")
    assert "Sooner" in board
    assert "Later" not in board
    assert "1 more coming up" in board
    assert re.search(r'value="no" aria-pressed="true"', board)


def test_the_pages_work_without_javascript(client, fake_matrix, db, people):
    event = film(db, people["nora"])
    signed_in(client, fake_matrix, NORA)
    for url in ("/events", "/events/new", f"/events/{event.id}"):
        page = client.get(url).text
        main = page[page.index("<main") :]
        assert "hx-" not in main
        assert 'name="viewport"' in page
        forms = re.findall(r"<form ([^>]*)>", main)
        assert forms
        assert all('method="post"' in f for f in forms)


def test_only_those_who_may_answer_are_offered_as_invited(client, fake_matrix, db, people):
    members.add_member(db, f"@vic:{SERVER}", "Vic", first_role="visitor")
    db.commit()
    signed_in(client, fake_matrix, NORA)
    page = client.get("/events/new").text
    assert "role Board" in page
    assert "role Visitor" not in page
    assert "> Vic<" not in page
    assert "> Bea<" in page


def test_no_such_event(client, fake_matrix, db, people):
    signed_in(client, fake_matrix, NORA)
    assert client.get("/events/999").status_code == 404
