"""Events in the calendar: the days on the web, and the entries on a member's phone."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

import pytest
import time_machine
from tests.conftest import SERVER, sign_in

from app.base import community, members
from app.base.models import ConfigKV, Space
from app.calendar import phone_calendar
from app.events import events
from app.events.dates import calendar_days, phone_entries
from app.events.events import EventSpec
from app.events.models import MAYBE, NO, YES, Event

NORA, TOM, BEA = (f"@{n}:{SERVER}" for n in ("nora", "tom", "bea"))
NOW = datetime(2027, 1, 12, 10, 0, tzinfo=UTC)  # a Tuesday
FRIDAY = date(2027, 1, 15)
DAY = timedelta(days=1)


@pytest.fixture(autouse=True)
def tuesday():
    with time_machine.travel(NOW, tick=False):
        yield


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


def at(db, day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=community.timezone(db))


def spec(db, starts: datetime, ends: datetime | None = None, **kw) -> EventSpec:
    space = events.open_spaces(db)[0].id
    return EventSpec(**{"title": "Film night", "starts_at": starts, "ends_at": ends,
                        "space_id": space, **kw})  # fmt: skip


def film(db, host, starts=None, ends=None, **kw) -> Event:
    event = events.create(db, host, spec(db, starts or at(db, FRIDAY, 20), ends, **kw))
    db.commit()
    return event


def answer(db, member, event, said, guests=None) -> None:
    events.answer(db, member, event, said, guests)
    db.commit()


def feed(client, db, member) -> str:
    raw = phone_calendar.create(db, member)
    db.commit()
    return read(client, raw)


def read(client, raw: str) -> str:
    r = client.get(f"/calendar/ics/{raw}.ics")
    assert r.status_code == 200
    return r.text.replace("\r\n ", "")


def signed_in(client, fake_matrix, who: str):
    client.cookies.clear()
    fake_matrix.user_id = who
    assert sign_in(client, fake_matrix).status_code == 303
    return client


# --- the web calendar ------------------------------------------------------------------


def shown(db, member, first=FRIDAY - DAY, last=FRIDAY + 3 * DAY) -> dict[date, list[str]]:
    return {d: [x.text for x in xs] for d, xs in calendar_days(db, member, first, last).items()}


def test_both_views_show_the_event_and_how_many_come(client, fake_matrix, db, people):
    event = film(db, people["nora"], ends=at(db, FRIDAY, 22))
    answer(db, people["tom"], event, YES, 2)
    signed_in(client, fake_matrix, TOM)
    for view in ("month", "week"):
        page = client.get(f"/calendar?view={view}&day={FRIDAY}").text
        assert f'href="/events/{event.id}"' in page
        assert "20:00\u201322:00 Film night" in page
        assert "4 people coming" in page
    assert "you said yes" in page
    assert "Theatre" in page


def test_a_member_who_is_not_invited_sees_it_too(db, people):
    film(db, people["nora"], user_ids=frozenset({people["bea"].id}))
    assert shown(db, people["tom"]) == {FRIDAY: ["20:00 Film night"]}


def test_the_filter_shows_only_events(client, fake_matrix, db, people):
    film(db, people["nora"])
    signed_in(client, fake_matrix, TOM)
    page = client.get("/calendar").text
    assert re.search(r'&type=events" class="chip', page)
    week = f"/calendar?view=week&day={FRIDAY}&type="
    only = client.get(week + "events").text
    assert "Film night" in only
    assert "No events." in only
    assert "Nothing rented." not in only
    for other in ("vehicle", "stays"):
        assert "Film night" not in client.get(week + other).text


def test_two_events_on_one_day_are_both_there_in_order(db, people):
    film(db, people["nora"])
    film(db, people["tom"], at(db, FRIDAY, 9), title="Breakfast")
    assert shown(db, people["nora"]) == {FRIDAY: ["09:00 Breakfast", "20:00 Film night"]}


def test_an_event_of_several_days_is_on_each_of_them(db, people):
    film(db, people["nora"], ends=at(db, FRIDAY + 2 * DAY, 16), title="Camp")
    days = {
        FRIDAY: ["from 20:00 Camp"],
        FRIDAY + DAY: ["all day Camp"],
        FRIDAY + 2 * DAY: ["until 16:00 Camp"],
    }
    assert shown(db, people["nora"]) == days
    # Also when the days asked for begin in the middle of it.
    assert shown(db, people["nora"], FRIDAY + DAY, FRIDAY + DAY) == {FRIDAY + DAY: ["all day Camp"]}


def test_an_end_at_midnight_is_not_on_the_next_day(db, people):
    film(db, people["nora"], ends=at(db, FRIDAY + DAY, 0))
    assert shown(db, people["nora"]) == {FRIDAY: ["20:00\u201300:00 Film night"]}


def test_a_cancelled_event_is_not_in_the_calendar(db, people):
    event = film(db, people["nora"])
    events.cancel(db, people["nora"], event, "The projector broke")
    db.commit()
    assert shown(db, people["nora"]) == {}


# --- the phone -------------------------------------------------------------------------


def test_done_when_a_yes_is_on_the_phone_and_moves_with_the_event(client, db, people):
    event = film(db, people["nora"], ends=at(db, FRIDAY, 22), agenda="Bring a pillow")
    answer(db, people["tom"], event, YES)
    raw = phone_calendar.create(db, people["tom"])
    db.commit()
    before = read(client, raw)
    assert f"UID:event-{event.id}@" in before
    assert "SUMMARY:Yes: Film night\r\n" in before
    assert f"DTSTART:{at(db, FRIDAY, 20).astimezone(UTC):%Y%m%dT%H%M%SZ}" in before
    assert f"DTEND:{at(db, FRIDAY, 22).astimezone(UTC):%Y%m%dT%H%M%SZ}" in before
    assert "LOCATION:Theatre" in before
    assert "TRANSP:OPAQUE" in before
    link = f"https://commons.example.test/events/{event.id}"
    assert f"URL:{link}\r\n" in before
    assert f"Bring a pillow\\nChange your answer in Commons: {link}" in before

    moved = spec(db, at(db, FRIDAY + DAY, 19), at(db, FRIDAY + DAY, 21))
    events.change(db, people["nora"], event, moved)
    db.commit()
    after = read(client, raw)
    # The same entry at another time, not a second one.
    assert after.count(f"UID:event-{event.id}@") == after.count("BEGIN:VEVENT") == 1
    assert f"DTSTART:{at(db, FRIDAY + DAY, 19).astimezone(UTC):%Y%m%dT%H%M%SZ}" in after
    assert "SUMMARY:Yes: Film night\r\n" in after


def test_a_change_never_looks_older_than_what_the_phone_has(client, db, people):
    """Apps skip an entry whose LAST-MODIFIED is not newer; an event has no such time."""
    film(db, people["nora"])
    assert "LAST-MODIFIED" not in feed(client, db, people["nora"])


def test_the_title_says_the_answer_or_asks_for_it(db, people):
    event = film(db, people["nora"])

    def entry():
        return phone_entries(db, people["tom"], FRIDAY)[0]

    assert (entry().summary, entry().busy) == ("Coming? Film night", False)
    assert entry().link == ("Answer in Commons", f"/events/{event.id}")
    answer(db, people["tom"], event, MAYBE)
    assert (entry().summary, entry().busy) == ("Maybe: Film night", False)
    # After the start nobody can answer any more, so it doesn't ask.
    with time_machine.travel(at(db, FRIDAY, 21), tick=False):
        assert entry().link[0] == "See it in Commons"
        bea = phone_entries(db, people["bea"], FRIDAY)[0]
        assert bea.summary == "Film night"


def test_a_no_and_a_cancelled_event_leave_the_phone(client, db, people):
    event = film(db, people["nora"])
    answer(db, people["tom"], event, NO)
    assert "event-" not in feed(client, db, people["tom"])
    assert "event-" in feed(client, db, people["nora"])
    events.cancel(db, people["nora"], event, "The projector broke")
    db.commit()
    assert "event-" not in feed(client, db, people["nora"])


def test_an_event_for_others_is_not_on_the_phone(db, people):
    film(db, people["nora"], user_ids=frozenset({people["bea"].id}))
    assert phone_entries(db, people["tom"], FRIDAY) == []
    assert len(phone_entries(db, people["bea"], FRIDAY)) == 1


def test_whole_days_are_an_all_day_entry(client, db, people):
    film(db, people["nora"], at(db, FRIDAY, 0), at(db, FRIDAY + 2 * DAY, 0), title="Camp")
    body = feed(client, db, people["nora"])
    assert "DTSTART;VALUE=DATE:20270115" in body
    assert "DTEND;VALUE=DATE:20270117" in body  # the day after the last one
    assert shown(db, people["nora"]) == {
        FRIDAY: ["all day Camp"],
        FRIDAY + DAY: ["all day Camp"],
    }


def test_without_an_end_the_phone_gets_none(client, db, people):
    film(db, people["nora"], space_id=None, call_link="https://call.example.test/film")
    body = feed(client, db, people["nora"])
    assert "DTSTART:" in body
    assert "DTEND" not in body
    assert "LOCATION:https://call.example.test/film" in body


def test_long_past_events_leave_the_phone(db, people):
    film(db, people["nora"])
    assert len(phone_entries(db, people["nora"], FRIDAY)) == 1
    assert phone_entries(db, people["nora"], FRIDAY + DAY) == []


def test_with_events_off_the_calendar_has_none(client, fake_matrix, db, people):
    film(db, people["nora"])
    db.add(ConfigKV(key="feature.events", value_json=False))
    db.commit()
    signed_in(client, fake_matrix, NORA)
    page = client.get(f"/calendar?day={FRIDAY}").text
    assert "Film night" not in page
    assert "type=events" not in page
    assert "event-" not in feed(client, db, people["nora"])
