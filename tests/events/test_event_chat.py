"""Events in the chat, without the model: what each tool says and does for whom. Whether
the real model understands the examples is in conversations.yaml."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import time_machine
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import select
from tests.conftest import INTERNAL_TOKEN, SERVER, calls, says

from app.base import chat_memory, community, members
from app.base.models import RolePermission, Space
from app.events import events
from app.events.events import EventSpec
from app.events.models import Event

AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
NOW = datetime(2027, 3, 10, 12, tzinfo=UTC)  # a Wednesday
FRIDAY = datetime(2027, 3, 12, 19, tzinfo=UTC)
DAY = timedelta(days=1)
TOOLS = {"coming_events", "answer_event", "create_event", "confirm_event"}


@pytest.fixture(autouse=True)
def clock():
    with time_machine.travel(NOW, tick=False) as moving:
        yield moving


@pytest.fixture
def people(db, log_signer):
    made = {
        n: members.add_member(db, f"@{n}:{SERVER}", n.title(), roles, signer=log_signer)
        for n, roles in (("nora", ()), ("tom", ()), ("mia", ()), ("bea", ("board",)))
    }
    for name in ("Theatre", "Sauna"):
        db.add(Space(property_id=community.main_property(db).id, slug=name.lower(), name=name))
    db.commit()
    return made


@pytest.fixture
def new(db, people):
    def make(title: str, starts_at: datetime = FRIDAY, **kw) -> Event:
        theatre = next(s.id for s in events.open_spaces(db) if s.name == "Theatre")
        event = events.create(
            db, people["nora"], EventSpec(title, starts_at, space_id=theatre, **kw), now=NOW
        )
        db.commit()
        return event

    return make


def post(client, sender="tom", direct=True, text="…") -> str:
    body = {
        "sender": f"@{sender}:{SERVER}", "room_id": f"!dm:{SERVER}", "text": text,
        "direct": direct, "history": [],
    }  # fmt: skip
    r = client.post("/internal/assistant", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["reply"]


def use(client, fake_model, tool: str, sender="tom", text="…", **args) -> str:
    """The model calls `tool` once for `sender`; what the tool told the model."""
    fake_model.steps.clear()
    fake_model.take(calls(tool, **args), says("Done."))
    post(client, sender, text=text)
    return fake_model.tool_results()[-1]


def read(client, fake_model, text: str, sender="tom", direct=True) -> str:
    """What the model reads with the message `text`."""
    fake_model.steps.clear()
    fake_model.take(says("Hi."))
    post(client, sender, direct, text)
    return fake_model.seen[-1][-1].content


def given(db, event, who) -> tuple[str, int] | None:
    db.expire_all()
    found = events.answer_of(event, who)
    return (found.answer, found.guests) if found else None


def titles(db) -> list[str]:
    db.expire_all()
    return [e.title for e in db.scalars(select(Event).order_by(Event.id))]


# --- which tools -----------------------------------------------------------------------


@pytest.mark.parametrize("direct", [True, False])
def test_the_tools_are_there_in_private_and_in_a_room(client, fake_model, people, direct):
    read(client, fake_model, "hi", direct=direct)
    assert set(fake_model.tools[-1]) >= TOOLS


def test_without_the_rights_there_is_only_the_list(client, fake_model, db, people):
    for right in db.scalars(
        select(RolePermission).where(
            RolePermission.permission.in_(("create_events", "answer_events"))
        )
    ):
        db.delete(right)
    db.commit()
    read(client, fake_model, "hi")
    assert set(fake_model.tools[-1]) & TOOLS == {"coming_events"}


def test_the_model_chooses_between_the_real_spaces(client, fake_model, people):
    read(client, fake_model, "hi")
    space = fake_model.schemas["create_event"]["parameters"]["properties"]["space"]
    assert set(space["enum"]) == {"", "Theatre", "Sauna"}


# --- looking things up -----------------------------------------------------------------


def test_the_list_says_what_is_on_who_comes_and_the_own_answer(client, fake_model, db, people, new):
    film = new("Film night")
    new("Garden day", FRIDAY - timedelta(days=1), user_ids=frozenset({people["mia"].id}))
    events.answer(db, people["tom"], film, "yes", 2)
    events.answer(db, people["mia"], film, "maybe")
    db.commit()
    first, second = use(client, fake_model, "coming_events").splitlines()
    assert "“Garden day”" in first
    assert "isn't invited" in first
    assert f"#{film.id} “Film night”, Fri 12 Mar 2027, 19:00, Theatre. " in second
    assert "Theatre is reserved until 21:00. Host: Nora." in second
    assert "Coming (4 with all guests): Nora; Tom, with 2 guests." in second
    assert "Maybe: Mia." in second
    assert "The member's answer: Yes, with 2 guests." in second


def test_nothing_planned(client, fake_model, people):
    assert use(client, fake_model, "coming_events") == "Nothing is planned yet."


def test_a_message_that_names_an_event_brings_it_along(client, fake_model, db, people, new):
    new("Film night", agenda="Bring popcorn")
    new("BBQ", FRIDAY + DAY)
    seen = read(client, fake_model, "is the film on friday?")
    assert "“Film night”" in seen
    assert "Bring popcorn" in seen
    assert "BBQ" not in seen
    assert "“BBQ”" in read(client, fake_model, "when is the bbq?")
    assert "#1" not in read(client, fake_model, "hello")


def test_a_message_that_names_a_space_brings_what_is_on_there(client, fake_model, db, people, new):
    new("Film night")
    off = new("Choir", FRIDAY + DAY)
    events.cancel(db, people["nora"], off, "Flu")
    db.commit()
    seen = read(client, fake_model, "is the theatre free on friday at 8?")
    assert "“Film night”" in seen
    assert "Theatre is reserved until 21:00." in seen
    assert "Choir" not in seen
    assert "Film night" not in read(client, fake_model, "is the sauna free on friday at 8?")


def test_a_cancelled_event_is_known_as_cancelled(client, fake_model, db, people, new):
    film = new("Film night")
    events.cancel(db, people["nora"], film, "The projector broke")
    db.commit()
    seen = read(client, fake_model, "is film night still on?")
    assert "Cancelled by Nora: The projector broke." in seen
    assert use(client, fake_model, "coming_events") == "Nothing is planned yet."


# --- answering -------------------------------------------------------------------------


def test_answering_and_changing_it(client, fake_model, db, people, new):
    film = new("Film night")
    said = use(client, fake_model, "answer_event", event="film", answer="yes", guests=2)
    assert "Yes, with 2 guests. People coming now, with all guests: 4." in said
    assert given(db, film, people["tom"]) == ("yes", 2)
    # Saying yes again without a number keeps the guests; a no brings nobody.
    use(client, fake_model, "answer_event", event=f"#{film.id}", answer="yes")
    assert given(db, film, people["tom"]) == ("yes", 2)
    use(client, fake_model, "answer_event", event=str(film.id), answer="no")
    assert given(db, film, people["tom"]) == ("no", 0)


@pytest.mark.parametrize(
    ("words", "said"),
    [("night", "More than one event could be meant"), ("breakfast", "No event fits those words")],
)
def test_an_event_that_is_not_clear_changes_nothing(
    client, fake_model, db, people, new, words, said
):
    film, games = new("Film night"), new("Games night", FRIDAY + DAY)
    told = use(client, fake_model, "answer_event", event=words, answer="yes")
    assert said in told
    assert "Film night" in told
    assert "Games night" in told
    assert given(db, film, people["tom"]) is None
    assert given(db, games, people["tom"]) is None


def test_the_rules_are_the_same_as_on_the_web(client, fake_model, db, people, new):
    full = new("Sauna evening", max_people=1)
    other = new("Budget talk", FRIDAY + DAY, user_ids=frozenset({people["mia"].id}))
    alone = new("Quiet hour", FRIDAY - DAY, guests_allowed=False)
    for event, extra, why in (
        (full, {}, "full"),
        (other, {}, "for other people"),
        (alone, {"guests": 1}, "without guests"),
    ):
        said = use(client, fake_model, "answer_event", event=event.title, answer="yes", **extra)
        assert said.startswith("Nothing was changed.")
        assert why in said
        assert given(db, event, people["tom"]) is None


def test_an_event_that_has_started_takes_no_answer(client, fake_model, clock, db, people, new):
    film = new("Film night")
    clock.move_to(FRIDAY + timedelta(minutes=5))
    said = use(client, fake_model, "answer_event", event="film", answer="yes")
    assert "Nothing was changed" in said
    assert given(db, film, people["tom"]) is None


# --- creating --------------------------------------------------------------------------

FILM = {"title": "Film night", "day": "friday", "time": "20:00", "space": "Theatre"}


def test_creating_takes_two_messages(client, fake_model, clock, db, people):
    fake_model.take(calls("create_event", **FILM), calls("confirm_event"), says("Right?"))
    post(client)
    drafted, too_soon = fake_model.tool_results()[-2:]
    assert "“Film night”, Fri 12 Mar 2027, 20:00, Theatre. " in drafted
    assert (
        "No end was given, so Theatre will be reserved until 22:00. All members are invited"
        in drafted
    )
    assert "hasn't seen the event yet" in too_soon
    assert titles(db) == []
    clock.shift(60)
    said = use(client, fake_model, "confirm_event", text="yes")
    assert said.startswith("Created: #")
    (event,) = db.scalars(select(Event))
    assert event.host_id == people["tom"].id
    assert event.starts_at == datetime(2027, 3, 12, 20, tzinfo=community.timezone(db))
    assert given(db, event, people["tom"]) == ("yes", 0)
    clock.shift(60)
    assert "no event waiting" in use(client, fake_model, "confirm_event")
    assert titles(db) == ["Film night"]


def test_everything_the_member_said_is_kept(client, fake_model, clock, db, people):
    use(
        client, fake_model, "create_event", title="Budget", day="2027-03-15", time="18:00",
        end="20:30", call_link="https://meet.example/x", agenda="Next year", max_people=5,
        only_for="the board, Mia",
    )  # fmt: skip
    clock.shift(60)
    use(client, fake_model, "confirm_event")
    (event,) = db.scalars(select(Event))
    assert event.ends_at - event.starts_at == timedelta(hours=2, minutes=30)
    assert (event.space_id, event.call_link) == (None, "https://meet.example/x")
    assert (event.agenda, event.max_people) == ("Next year", 5)
    assert {i.role.slug if i.role else i.user.display_name for i in event.invites} == {
        "board", "Mia",
    }  # fmt: skip


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"time": ""}, "Ask when it starts"),
        ({"time": "evening"}, "Can't read the time"),
        ({"day": "2027-03-09"}, "That time has passed"),
        ({"space": ""}, "Say where it is"),
        ({"title": " "}, "needs a few words"),
        ({"only_for": "Zoltan"}, "No member or role is called Zoltan"),
        ({"call_link": "meet.example"}, "Paste the whole link"),
    ],
)
def test_what_is_missing_or_wrong_is_said_and_nothing_waits(
    client, fake_model, clock, db, people, change, why
):
    assert why in use(client, fake_model, "create_event", **{**FILM, **change})
    clock.shift(60)
    assert "no event waiting" in use(client, fake_model, "confirm_event")


@pytest.mark.parametrize(
    ("day", "text", "right"),
    [
        ("2027-03-13", "film night on Friday at 8", False),  # worked out, and a Saturday
        ("2027-03-12", "film night on Friday at 8", True),
        ("2027-03-13", "film night on the 13th at 8", True),
        ("friday", "film night on friday at 8", True),
    ],
)
def test_a_date_the_model_got_wrong_is_not_taken(client, fake_model, people, day, text, right):
    said = use(client, fake_model, "create_event", text=text, **{**FILM, "day": day})
    assert said.startswith("Not created yet") == right
    assert ("is a Saturday, but the member said friday" in said) != right


def test_the_same_event_again_points_to_the_one_waiting(client, fake_model, clock, people):
    use(client, fake_model, "create_event", **FILM)
    clock.shift(60)
    assert "already written down" in use(client, fake_model, "create_event", **FILM)
    assert use(client, fake_model, "confirm_event").startswith("Created")


def test_a_yes_after_an_invitation_creates_no_older_draft(
    client, fake_model, clock, db, people, new
):
    use(client, fake_model, "create_event", title="Bread baking", day="sunday", time="10:00",
        space="Sauna")  # fmt: skip
    clock.shift(60)
    film = new("Film night")
    news = [HumanMessage("Nora is hosting “Film night”"), AIMessage("Film night! Coming?")]
    thread = chat_memory.private_thread(people["tom"])
    chat_memory.remember(db, thread, None, news, datetime.now(UTC))
    db.commit()
    clock.shift(60)
    assert "“Film night”" in read(client, fake_model, "yes")
    assert "Ask them if they mean the event" in use(client, fake_model, "confirm_event", text="yes")
    assert titles(db) == [film.title]


def test_a_taken_space_is_said_at_once_with_who_has_it_and_until_when(
    client, fake_model, clock, db, people, new
):
    new("Choir", FRIDAY - timedelta(minutes=30))  # 19:30 to 21:30 in Stockholm
    said = use(client, fake_model, "create_event", **FILM)
    assert said.startswith("Nothing was changed. Theatre is taken then: “Choir”, Fri 12 Mar 2027")
    assert "hosted by Nora" in said
    clock.shift(60)
    assert "no event waiting" in use(client, fake_model, "confirm_event")
    drafted = use(client, fake_model, "create_event", **{**FILM, "space": "Sauna"})
    assert "Sauna will be reserved until" in drafted


def test_a_space_taken_before_the_yes_creates_nothing(client, fake_model, clock, db, people, new):
    use(client, fake_model, "create_event", **FILM)
    new("Choir")
    clock.shift(60)
    said = use(client, fake_model, "confirm_event", text="yes")
    assert "Theatre is taken then: “Choir”" in said
    assert titles(db) == ["Choir"]


def test_with_an_end_nothing_is_said_about_the_reservation(client, fake_model, people):
    drafted = use(client, fake_model, "create_event", **FILM, end="23:00")
    assert "reserved" not in drafted


def test_someone_who_lost_the_right_creates_nothing(client, fake_model, clock, db, people):
    use(client, fake_model, "create_event", **FILM)
    for right in db.scalars(
        select(RolePermission).where(RolePermission.permission == "create_events")
    ):
        db.delete(right)
    db.commit()
    clock.shift(60)
    use(client, fake_model, "confirm_event")
    assert titles(db) == []
