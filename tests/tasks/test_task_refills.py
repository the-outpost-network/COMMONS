"""A task that brings something logs the amount when it is marked done.

Through the rules (app/tasks/tasks.py), the Tasks page and the chat: the amount is an
added entry by whoever marks the task done; without one, what they added earlier the
same day is linked instead; 0 links nothing; the task shows its entry; and with
Resources switched off, tasks work without any of this.
"""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from sqlalchemy import select
from tests.conftest import INTERNAL_TOKEN, SERVER, calls, says, sign_in

from app.base import features, members
from app.base.models import ConfigKV, utcnow
from app.i18n import en
from app.resources import categories, ledger
from app.resources.models import ResourceEntry
from app.tasks import tasks
from app.tasks.models import Task
from app.tasks.tasks import TaskError, TaskSpec

NORA, TOM, BEA = (f"@{n}:{SERVER}" for n in ("nora", "tom", "bea"))
ROOM = f"!dm:{SERVER}"
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}


@pytest.fixture
def people(db, log_signer):
    made = {
        "nora": members.add_member(db, NORA, "Nora", signer=log_signer),
        "tom": members.add_member(db, TOM, "Tom", signer=log_signer),
        "bea": members.add_member(db, BEA, "Bea", ("board",), signer=log_signer),
    }
    db.commit()
    return made


@pytest.fixture
def wood(db):
    c = categories.create(
        db,
        categories.CategorySpec(
            slug="firewood", name="Firewood", unit="m³", kind="stock", capacity=20
        ),
    )
    db.commit()
    return c


def given(db, people, wood, to="nora", title="Collect firewood", resource=True) -> Task:
    """A task for the woodshed (or for nothing), taken by `to`."""
    spec = TaskSpec(title=title, resource_id=wood.id if resource else None)
    task = tasks.create(db, people[to], spec)
    tasks.take(db, people[to], task)
    db.commit()
    return task


def added(db) -> list[tuple[str, float]]:
    """(who, amount) of every added entry, oldest first."""
    rows = db.scalars(
        select(ResourceEntry).where(ResourceEntry.entry_type == "add").order_by(ResourceEntry.id)
    )
    return [(r.member.display_name, r.amount) for r in rows]


def level(db, wood) -> float | None:
    return ledger.level(db, wood).value


# --- the rules ------------------------------------------------------------------------


def test_the_amount_brought_is_an_added_entry_by_who_marks_it_done(db, people, wood):
    task = given(db, people, wood)
    assert tasks.refill_unit(db, task) == "m³"
    tasks.mark_done(db, people["nora"], task, brought=3)
    db.commit()
    assert task.is_done
    assert added(db) == [("Nora", 3)]
    assert level(db, wood) == 3
    assert task.entry_id is not None
    assert "Firewood added 3 m³" in tasks.entry_text(db, task)


def test_the_board_finishing_someone_elses_task_logs_in_its_own_name(db, people, wood):
    task = given(db, people, wood, to="tom")
    tasks.mark_done(db, people["bea"], task, brought=2)
    db.commit()
    assert added(db) == [("Bea", 2)]


def test_without_an_amount_what_they_added_earlier_today_is_linked(db, people, wood):
    task = given(db, people, wood)
    earlier = ledger.add_entry(db, people["nora"], wood, "add", 3, channel="matrix")
    db.commit()
    tasks.mark_done(db, people["nora"], task)
    db.commit()
    assert task.entry_id == earlier.id
    assert added(db) == [("Nora", 3)]  # nothing logged twice
    assert level(db, wood) == 3


def test_only_ones_own_entry_from_today_that_no_task_has_is_linked(db, people, wood):
    yesterday = utcnow() - timedelta(days=1)
    ledger.add_entry(db, people["nora"], wood, "add", 1, channel="web", now=yesterday)
    ledger.add_entry(db, people["tom"], wood, "add", 2, channel="web")
    db.commit()
    first, second = given(db, people, wood), given(db, people, wood, title="More firewood")
    mine = ledger.add_entry(db, people["nora"], wood, "add", 3, channel="web")
    db.commit()
    tasks.mark_done(db, people["nora"], first)
    tasks.mark_done(db, people["nora"], second)
    db.commit()
    assert first.entry_id == mine.id
    assert second.entry_id is None


def test_an_undone_entry_is_not_linked(db, people, wood):
    task = given(db, people, wood)
    entry = ledger.add_entry(db, people["nora"], wood, "add", 3, channel="web")
    ledger.correct_entry(db, people["nora"], entry, 0, channel="web", void=True)
    db.commit()
    assert tasks.earlier_refill(db, people["nora"], task, utcnow()) is None


def test_zero_says_it_brought_nothing(db, people, wood):
    task = given(db, people, wood, title="Clean the woodshed")
    ledger.add_entry(db, people["nora"], wood, "add", 3, channel="web")
    tasks.mark_done(db, people["nora"], task, brought=0)
    db.commit()
    assert task.is_done
    assert task.entry_id is None
    assert added(db) == [("Nora", 3)]


def test_an_amount_that_cant_be_logged_leaves_the_task_open(db, people, wood):
    task = given(db, people, wood)
    with pytest.raises(TaskError, match="more than Firewood can hold"):
        tasks.mark_done(db, people["nora"], task, brought=500)
    db.rollback()
    assert not tasks.get(db, task.id).is_done
    assert added(db) == []


def test_a_task_without_a_resource_or_with_an_archived_one_logs_nothing(db, people, wood):
    plain = given(db, people, wood, title="Fix the gate", resource=False)
    assert tasks.refill_unit(db, plain) is None
    task = given(db, people, wood)
    categories.archive(db, wood)
    db.commit()
    assert tasks.refill_unit(db, task) is None
    tasks.mark_done(db, people["nora"], task, brought=3)
    db.commit()
    assert task.is_done
    assert added(db) == []


def test_reopening_keeps_the_entry_and_finishing_again_logs_nothing_more(db, people, wood):
    task = given(db, people, wood)
    tasks.mark_done(db, people["nora"], task, brought=3)
    entry = task.entry_id
    tasks.reopen(db, people["nora"], task)
    assert task.entry_id == entry
    assert tasks.refill_unit(db, task) is None
    tasks.mark_done(db, people["nora"], task, brought=3)
    db.commit()
    assert task.entry_id == entry
    assert added(db) == [("Nora", 3)]


def test_the_task_keeps_its_entry_when_the_entry_is_undone(db, people, wood):
    task = given(db, people, wood)
    tasks.mark_done(db, people["nora"], task, brought=3)
    db.commit()
    ledger.correct_entry(
        db, people["nora"], ledger.get(db, task.entry_id), 0, channel="web", void=True
    )
    db.commit()
    assert task.is_done
    assert "undone" in tasks.entry_text(db, task)


def test_with_resources_off_tasks_finish_without_an_amount(db, people, wood):
    task = given(db, people, wood)
    db.merge(ConfigKV(key=features.key("resources"), value_json=False))
    db.commit()
    assert tasks.refill_unit(db, task) is None
    tasks.mark_done(db, people["nora"], task, brought=3)
    db.commit()
    assert task.is_done
    assert task.entry_id is None
    assert tasks.entry_text(db, task) is None


# --- the Tasks page -----------------------------------------------------------------------


def signed_in(client, fake_matrix, who: str):
    client.cookies.clear()
    fake_matrix.user_id = who
    assert sign_in(client, fake_matrix).status_code == 303
    page = client.get("/tasks").text
    client.token = re.search(r'name="csrf_token" value="([0-9a-f]+)"', page).group(1)
    return client


def done(client, task: Task, brought: str = ""):
    data = {"csrf_token": client.token, "brought": brought}
    return client.post(f"/tasks/{task.id}/done", data=data, follow_redirects=False)


def test_the_page_asks_how_much_only_for_a_task_that_can_bring_something(
    client, fake_matrix, db, people, wood
):
    refill = given(db, people, wood)
    plain = given(db, people, wood, title="Fix the gate", resource=False)
    page = signed_in(client, fake_matrix, NORA).get("/tasks").text
    assert f'id="brought-{refill.id}"' in page
    assert f'id="brought-{plain.id}"' not in page
    assert "Brought (m³)" in page


def test_done_on_the_page_logs_the_amount_and_the_task_shows_it(
    client, fake_matrix, db, people, wood
):
    task = given(db, people, wood)
    signed_in(client, fake_matrix, NORA)
    assert done(client, task, "2,5").status_code == 303
    db.expire_all()
    assert added(db) == [("Nora", 2.5)]
    page = client.get(f"/tasks/{task.id}").text
    assert "Logged with it:" in page
    assert "Firewood added 2.5 m³" in page


def test_an_empty_field_logs_nothing(client, fake_matrix, db, people, wood):
    task = given(db, people, wood)
    signed_in(client, fake_matrix, NORA)
    assert done(client, task).status_code == 303
    db.expire_all()
    assert tasks.get(db, task.id).is_done
    assert added(db) == []


def test_a_wrong_amount_on_the_page_says_why_and_changes_nothing(
    client, fake_matrix, db, people, wood
):
    task = given(db, people, wood)
    signed_in(client, fake_matrix, NORA)
    r = done(client, task, "lots")
    assert r.status_code == 409
    assert en.TASK_BAD_AMOUNT in r.text
    db.expire_all()
    assert not tasks.get(db, task.id).is_done


# --- the chat -------------------------------------------------------------------------------


def use(client, fake_model, tool: str, sender=NORA, **args) -> str:
    """The model calls `tool` once for `sender`; what the tool told the model."""
    fake_model.steps.clear()
    fake_model.take(calls(tool, **args), says("Done."))
    body = {"sender": sender, "room_id": ROOM, "text": "…", "direct": True, "history": []}
    r = client.post("/internal/assistant", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return fake_model.tool_results()[-1]


def test_finishing_in_chat_without_an_amount_asks_first(client, fake_model, db, people, wood):
    task = given(db, people, wood)
    said = use(client, fake_model, "finish_task", task=f"#{task.id}")
    assert said.startswith("Not done yet:")
    assert "Firewood" in said
    assert "m³" in said
    db.expire_all()
    assert not tasks.get(db, task.id).is_done


def test_firewood_is_done_and_3_cubic_metres(client, fake_model, db, people, wood):
    """The issue's "done when": the task is done, the level is 3 m³ higher, and
    nothing was logged twice."""
    task = given(db, people, wood)
    said = use(client, fake_model, "finish_task", task="firewood", brought=3)
    assert said.startswith("Marked as done:")
    assert "Firewood added 3 m³" in said
    db.expire_all()
    assert tasks.get(db, task.id).is_done
    assert level(db, wood) == 3
    assert added(db) == [("Nora", 3)]


def test_zero_in_chat_finishes_without_an_entry(client, fake_model, db, people, wood):
    task = given(db, people, wood, title="Clean the woodshed")
    said = use(client, fake_model, "finish_task", task=f"#{task.id}", brought=0)
    assert said == en.TASK_CHAT_FINISHED.format(task=f"#{task.id} Clean the woodshed")
    assert added(db) == []


def test_logging_a_refill_names_the_open_task_and_finishing_links_it(
    client, fake_model, db, people, wood
):
    task = given(db, people, wood)
    given(db, people, wood, to="tom", title="Stack firewood")
    said = use(
        client, fake_model, "log_entry", resource="firewood", what_happened="added", amount=3
    )
    assert f"#{task.id} Collect firewood" in said
    assert "Stack firewood" not in said  # Tom's, not Nora's
    said = use(client, fake_model, "finish_task", task=f"#{task.id}")
    assert said.startswith("Marked as done:")
    assert added(db) == [("Nora", 3)]


def test_using_up_names_no_task(client, fake_model, db, people, wood):
    given(db, people, wood)
    ledger.add_entry(db, people["nora"], wood, "add", 5, channel="web")
    db.commit()
    said = use(client, fake_model, "log_entry", resource="firewood", what_happened="used", amount=1)
    assert "Collect firewood" not in said


def test_a_done_task_in_chat_says_what_it_brought(client, fake_model, db, people, wood):
    task = given(db, people, wood)
    tasks.mark_done(db, people["nora"], task, brought=3)
    db.commit()
    said = use(client, fake_model, "look_up", words="firewood")
    assert "Logged with it:" in said
