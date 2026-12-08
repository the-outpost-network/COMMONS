"""The ledger's tools in the chat: what the model can do and see, always as the member."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import update
from sqlalchemy.exc import DBAPIError, IntegrityError
from tests.conftest import INTERNAL_TOKEN, SERVER, calls, says

from app.base import events, members
from app.base.models import utcnow
from app.i18n import en
from app.resources import categories, ledger
from app.resources.chat_ledger import LogRequest, occurred_at
from app.resources.chat_levels import HISTORY_MAX
from app.resources.models import ResourceEntry

NORA = f"@nora:{SERVER}"
BOB = f"@bob:{SERVER}"
ADA = f"@ada:{SERVER}"
ROOM = f"!dm:{SERVER}"
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
TZ = ZoneInfo("Europe/Stockholm")
Spec = categories.CategorySpec


@pytest.fixture
def resources(db):
    water = categories.create(
        db,
        Spec(slug="water", name="Water", unit="l", kind="stock", shortage_threshold=1000,
             capacity=3000, aliases=["tank", "water tank"]),
    )  # fmt: skip
    wood = categories.create(
        db,
        Spec(slug="firewood", name="Firewood", unit="m³", kind="stock", shortage_threshold=2,
             aliases=["wood", "logs"]),
    )  # fmt: skip
    db.commit()
    return water, wood


@pytest.fixture
def bob(db):
    m = members.add_member(db, BOB, "Bob")
    db.commit()
    return m


@pytest.fixture
def ada(db, log_signer):
    m = members.add_member(db, ADA, "Ada", ("admin",), signer=log_signer)
    db.commit()
    return m


def use(client, fake_model, tool: str, sender: str = NORA, **args) -> str:
    """The model calls `tool` once for `sender`; what the tool told the model."""
    fake_model.steps.clear()
    fake_model.take(calls(tool, **args), says("Done."))
    r = client.post(
        "/internal/assistant",
        json={"sender": sender, "room_id": ROOM, "text": "…"},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    return fake_model.tool_results()[-1]


def offered(client, fake_model, sender: str = NORA) -> list[str]:
    fake_model.steps.clear()
    fake_model.tools.clear()
    fake_model.take(says("Hi."))
    client.post(
        "/internal/assistant",
        json={"sender": sender, "room_id": ROOM, "text": "hi"},
        headers=AUTH,
    )
    return fake_model.tools[-1]


def logged(db, member, category, entry_type, amount, minutes_ago=0, note=None):
    """An entry written `minutes_ago` minutes ago by the real clock (the DB checks it too)."""
    when = utcnow() - timedelta(minutes=minutes_ago)
    e = ledger.add_entry(
        db, member, category, entry_type, amount, channel="matrix", note=note, now=when
    )
    db.commit()
    return e


def rows(db) -> list[ResourceEntry]:
    db.expire_all()
    return db.query(ResourceEntry).order_by(ResourceEntry.id).all()


# -- which tools ----------------------------------------------------------------------


def test_the_ledger_tools_are_offered_when_there_are_resources(client, db, nora, fake_model):
    assert "log_entry" not in offered(client, fake_model)
    categories.create(db, Spec(slug="water", name="Water", unit="l", kind="stock"))
    db.commit()
    tools = offered(client, fake_model)
    for name in ("resource_levels", "log_entry", "correct_entry", "recent_entries"):
        assert name in tools


# -- log_entry ------------------------------------------------------------------------


def test_log_entry_names_the_resources_and_their_units(client, db, nora, resources, fake_model):
    use(client, fake_model, "resource_levels")
    assert "Water (l), Firewood (m³)." in fake_model.described["log_entry"]


def test_log_entry_writes_as_the_member_and_says_the_new_level(
    client, db, nora, resources, fake_model
):
    heard = []
    stop = events.subscribe(heard.append)
    try:
        result = use(
            client, fake_model, "log_entry",
            resource="firewood", what_happened="used", amount=2, unit="m³",
        )  # fmt: skip
    finally:
        stop()
    (e,) = rows(db)
    assert (e.entry_type, e.amount, e.user_id, e.channel) == ("use", 2, nora.id, "matrix")
    assert result.startswith("Logged: Firewood used 2 m³, by Nora, ")
    assert "Firewood is now at -2 m³." in result  # counted from 0: no reading yet
    assert [h.kind for h in heard if h.kind.startswith("ledger.entry_")] == ["ledger.entry_added"]


@pytest.mark.parametrize(
    ("what", "entry_type"),
    [("used", "use"), ("added", "add"), ("reading", "reading")],
)
def test_what_happened_is_the_entry_type(client, db, nora, resources, fake_model, what, entry_type):
    use(client, fake_model, "log_entry", resource="water", what_happened=what, amount=100)
    assert rows(db)[0].entry_type == entry_type


def test_chat_words_find_the_resource_and_warn_when_low(client, db, nora, resources, fake_model):
    use(client, fake_model, "log_entry", resource="water tank",
        what_happened="reading", amount=1850)  # fmt: skip
    result = use(client, fake_model, "log_entry", resource="the tank",
                 what_happened="used", amount=900, unit="litres")  # fmt: skip
    assert "Water is now at 950 l." in result
    assert en.LOG_RUNNING_LOW in result


def test_yesterday_and_time(client, db, nora, resources, fake_model):
    use(client, fake_model, "log_entry", resource="wood", what_happened="used",
        amount=1.5, day="yesterday", time="21:00", note="sauna")  # fmt: skip
    (e,) = rows(db)
    local = e.occurred_at.astimezone(TZ)
    assert (local.hour, local.minute) == (21, 0)
    assert local.date() == (utcnow().astimezone(TZ) - timedelta(days=1)).date()
    assert e.note == "sauna"


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ({"resource": "petrol", "what_happened": "used", "amount": 2},
         en.LOG_WHICH_RESOURCE.format(names="Water, Firewood")),
        ({"resource": "firewood", "what_happened": "used", "amount": 2, "unit": "kg"},
         en.LOG_WRONG_UNIT.format(name="Firewood", unit="m³", given="kg")),
        ({"resource": "water", "what_happened": "added", "amount": 999_999},
         "more than Water can hold"),
        ({"resource": "water", "what_happened": "used", "amount": 0}, "more than 0"),
        ({"resource": "water", "what_happened": "used", "amount": 5, "time": "25:00"},
         "the time isn't valid"),
    ],
)  # fmt: skip
def test_log_entry_says_what_is_wrong_and_writes_nothing(
    client, db, nora, resources, fake_model, args, expected
):
    assert expected in use(client, fake_model, "log_entry", **args)
    assert rows(db) == []


def test_arguments_outside_the_schema_are_told_to_the_model(
    client, db, nora, resources, fake_model
):
    result = use(client, fake_model, "log_entry", resource="water", what_happened="deleted",
                 amount=5)  # fmt: skip
    assert "what_happened" in result
    assert rows(db) == []


def test_there_is_no_way_to_log_for_someone_else(client, db, nora, bob, resources, fake_model):
    result = use(client, fake_model, "log_entry", resource="water", what_happened="used",
                 amount=5, member="@bob:example.test")  # fmt: skip
    (e,) = rows(db)  # the unknown argument is dropped; the writer is the sender
    assert e.user_id == nora.id != bob.id
    assert "by Nora" in result


def test_a_future_time_is_refused(client, db, nora, resources, fake_model, monkeypatch):
    import app.base.assistant

    # 10:00 UTC = 11:00 in Stockholm, so 15:00 today is in the future.
    monkeypatch.setattr(
        app.base.assistant, "utcnow", lambda: datetime(2026, 11, 11, 10, 0, tzinfo=UTC)
    )
    result = use(client, fake_model, "log_entry", resource="water",
                 what_happened="reading", amount=900, time="15:00")  # fmt: skip
    assert "can't be in the future" in result
    assert rows(db) == []


def test_a_flow_resource_takes_no_reading(client, db, nora, fake_model):
    categories.create(db, Spec(slug="gas", name="Gas", unit="kg", kind="flow"))
    db.commit()
    result = use(client, fake_model, "log_entry", resource="gas",
                 what_happened="reading", amount=5)  # fmt: skip
    assert "Was that used / added for Gas?" in result
    assert rows(db) == []


def test_an_archived_resource_is_unknown(client, db, nora, resources, fake_model):
    water, _ = resources
    categories.archive(db, water)
    db.commit()
    result = use(client, fake_model, "log_entry", resource="water", what_happened="used",
                 amount=5)  # fmt: skip
    assert "I know: Firewood." in result


def test_occurred_at_rejects_bad_times():
    with pytest.raises(ledger.LedgerError):
        occurred_at(LogRequest("water", "use", 1, time="25:00"), utcnow(), TZ)


# -- correct_entry ----------------------------------------------------------------------


def test_undo_inside_the_window_keeps_the_entry_in_the_history(
    client, db, nora, resources, fake_model
):
    water, _ = resources
    logged(db, nora, water, "reading", 1000, minutes_ago=60)
    wrong = logged(db, nora, water, "use", 300, minutes_ago=2)
    result = use(client, fake_model, "correct_entry", undo=True)
    assert result.startswith(f"Undone: #{wrong.id} Water used (by Nora, ")
    assert "Water is now at 1,000 l." in result
    *_, fix = rows(db)
    assert (fix.entry_type, fix.void, fix.corrects_id, fix.user_id, fix.channel) == (
        "correction", True, wrong.id, nora.id, "matrix"
    )  # fmt: skip
    assert db.get(ResourceEntry, wrong.id).amount == 300  # the original is untouched
    history = use(client, fake_model, "recent_entries", resource="water")
    assert "(undone, no longer counts)" in history


def test_fix_inside_the_window_edits(client, db, nora, resources, fake_model):
    _, wood = resources
    e = logged(db, nora, wood, "use", 2, minutes_ago=3)
    result = use(client, fake_model, "correct_entry", correct_amount=1.5)
    assert result.startswith(f"Fixed: #{e.id} Firewood used (by Nora, ")
    assert "2 m³ → 1.5 m³." in result
    (only,) = rows(db)  # no correction row: an edit within 15 minutes
    assert (only.amount, only.edited_at is not None) == (1.5, True)


def test_fix_outside_the_window_adds_a_correction(client, db, nora, resources, fake_model):
    _, wood = resources
    logged(db, nora, wood, "reading", 5, minutes_ago=60)
    e = logged(db, nora, wood, "use", 2, minutes_ago=20)
    result = use(client, fake_model, "correct_entry", resource="firewood", correct_amount=1.5,
                 unit="m³")  # fmt: skip
    assert result.startswith(f"Corrected: #{e.id} Firewood used")
    assert "Firewood is now at 3.5 m³." in result
    assert db.get(ResourceEntry, e.id).amount == 2


def test_the_last_entry_of_a_named_resource(client, db, nora, resources, fake_model):
    water, wood = resources
    w = logged(db, nora, wood, "use", 2, minutes_ago=30)
    logged(db, nora, water, "use", 50, minutes_ago=25)
    result = use(client, fake_model, "correct_entry", resource="firewood", correct_amount=1.5)
    assert result.startswith(f"Corrected: #{w.id} Firewood used")


def test_nothing_to_undo_unknown_numbers_and_twice(client, db, nora, resources, fake_model):
    assert use(client, fake_model, "correct_entry", undo=True) == en.FIX_NOTHING_YET
    assert use(client, fake_model, "correct_entry", entry_number=999, undo=True) == (
        en.FIX_NOT_FOUND.format(ref=999)
    )
    water, _ = resources
    e = logged(db, nora, water, "use", 300, minutes_ago=30)
    use(client, fake_model, "correct_entry", undo=True)
    assert f"#{e.id} is already undone" in use(client, fake_model, "correct_entry", undo=True)


def test_another_member_cannot_fix_my_entry(client, db, nora, bob, resources, fake_model):
    water, _ = resources
    e = logged(db, nora, water, "use", 300, minutes_ago=2)
    refused = en.FIX_NOT_YOURS.format(ref=e.id)
    assert use(client, fake_model, "correct_entry", BOB, entry_number=e.id, undo=True) == refused
    assert (
        use(client, fake_model, "correct_entry", BOB, entry_number=e.id, correct_amount=1)
        == refused
    )
    # Without a number it only ever reaches Bob's own entries.
    assert use(client, fake_model, "correct_entry", BOB, undo=True) == en.FIX_NOTHING_YET
    (only,) = rows(db)
    assert only.amount == 300


@pytest.mark.parametrize("minutes_ago", [2, 20])
def test_an_admin_corrects_by_number(client, db, nora, ada, resources, fake_model, minutes_ago):
    water, _ = resources
    e = logged(db, nora, water, "use", 300, minutes_ago=minutes_ago)
    result = use(client, fake_model, "correct_entry", ADA, entry_number=e.id, correct_amount=250)
    # Never an in-place edit of someone else's entry, even inside the window.
    assert result.startswith(f"Corrected: #{e.id} Water used (by Nora, ")
    *_, fix = rows(db)
    assert (fix.user_id, fix.corrects_id, fix.amount) == (ada.id, e.id, 250)
    assert db.get(ResourceEntry, e.id).edited_at is None


# -- resource_levels and recent_entries --------------------------------------------------


def test_levels_are_written_by_code_from_the_ledger(client, db, nora, resources, fake_model):
    water, wood = resources
    logged(db, nora, water, "reading", 1850, minutes_ago=180)
    logged(db, nora, water, "use", 120, minutes_ago=60)
    logged(db, nora, wood, "reading", 1.5, minutes_ago=72 * 60)
    lines = use(client, fake_model, "resource_levels").split("\n")
    assert lines[0] == "Water: 1,730 l (last reading 3 h ago by Nora)."
    assert lines[1].startswith("Firewood: 1.5 m³ (last reading 3 days ago by Nora).")
    assert en.LEVEL_LOW.format(threshold="2", unit="m³") in lines[1]
    assert en.LEVEL_STALE in lines[1]


def test_levels_of_one_resource_and_an_unknown_one(client, db, nora, resources, fake_model):
    water, _ = resources
    logged(db, nora, water, "reading", 1850, minutes_ago=180)
    one = use(client, fake_model, "resource_levels", resource="the water tank")
    assert one.startswith("Water: 1,850 l (last reading 3 h ago by Nora).")
    assert "Firewood" not in one
    unknown = use(client, fake_model, "resource_levels", resource="petrol")
    assert unknown == en.LEVEL_WHICH.format(names="Water, Firewood")


def test_recent_entries_with_numbers_corrections_and_notes(
    client, db, nora, ada, resources, fake_model
):
    _, wood = resources
    r = logged(db, nora, wood, "reading", 4, minutes_ago=300)
    u = logged(db, nora, wood, "use", 2, minutes_ago=120, note="sauna")
    ledger.correct_entry(db, ada, u, 1.5, channel="web")
    db.commit()
    head, first, second = use(client, fake_model, "recent_entries", resource="wood").split("\n")
    assert head == "Last 2 Firewood entries:"
    assert first.startswith(f"#{u.id} ")
    assert "Nora used 2 m³ (corrected to 1.5 m³)" in first
    assert first.endswith('"sauna"')
    assert second.startswith(f"#{r.id} ")


def test_recent_entries_count_is_capped(client, db, nora, resources, fake_model):
    water, _ = resources
    for i in range(HISTORY_MAX + 3):
        logged(db, nora, water, "use", 1, minutes_ago=i)
    result = use(client, fake_model, "recent_entries", resource="water", count=100)
    assert result.count("\n#") == HISTORY_MAX
    assert use(client, fake_model, "recent_entries", resource="firewood") == (
        en.HISTORY_NONE.format(name="Firewood")
    )


def test_look_up_finds_a_resource_by_its_chat_word(client, db, nora, resources, fake_model):
    water, _ = resources
    logged(db, nora, water, "reading", 1850)
    result = use(client, fake_model, "look_up", words="the tank")
    assert result.startswith("Water: 1,850 l")


# -- the database ----------------------------------------------------------------------


def test_database_refuses_turning_an_undo_into_something_else(db, nora, resources):
    water, _ = resources
    e = logged(db, nora, water, "use", 300, minutes_ago=2)
    fix = ledger.fix_entry(db, nora, e, None, channel="matrix")
    db.commit()
    with pytest.raises(DBAPIError, match="only amount, note and time"):
        db.execute(update(ResourceEntry).where(ResourceEntry.id == fix.row.id).values(void=False))
    db.rollback()


def test_only_a_correction_can_be_void(db, nora, resources):
    water, _ = resources
    now = utcnow()
    db.add(
        ResourceEntry(category_id=water.id, user_id=nora.id, channel="web", entry_type="use",
                      amount=1, occurred_at=now, created_at=now, void=True)
    )  # fmt: skip
    with pytest.raises(IntegrityError, match="ck_resource_entry_void"):
        db.flush()
    db.rollback()
