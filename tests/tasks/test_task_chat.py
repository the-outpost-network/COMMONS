"""Tasks in the private chat, without the model: what each tool says and does
for whom. Whether the real model understands the examples is in conversations.yaml."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select
from tests.conftest import INTERNAL_TOKEN, SERVER, calls, says

from app.base import members
from app.base.models import ChatDraft
from app.i18n import en
from app.tasks import chat, tasks
from app.tasks.models import Task
from app.tasks.tasks import TaskSpec

ROOM = f"!dm:{SERVER}"
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
NORA, TOM, BEA = (f"@{n}:{SERVER}" for n in ("nora", "tom", "bea"))


@pytest.fixture
def people(db, log_signer):
    made = {
        "nora": members.add_member(db, NORA, "Nora", signer=log_signer),
        "tom": members.add_member(db, TOM, "Tom", signer=log_signer),
        "bea": members.add_member(db, BEA, "Bea", ("board",), signer=log_signer),
    }
    db.commit()
    return made


def post(client, sender=NORA, direct=True, text="…"):
    body = {"sender": sender, "room_id": ROOM, "text": text, "direct": direct, "history": []}
    r = client.post("/internal/assistant", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["reply"]


def use(client, fake_model, tool: str, sender=NORA, **args) -> str:
    """The model calls `tool` once for `sender`; what the tool told the model."""
    fake_model.steps.clear()
    fake_model.take(calls(tool, **args), says("Done."))
    post(client, sender)
    return fake_model.tool_results()[-1]


def offered(client, fake_model, sender=NORA, direct=True) -> list[str]:
    fake_model.steps.clear()
    fake_model.take(says("Hi."))
    post(client, sender, direct)
    return fake_model.tools[-1]


def new(db, by, title, **kw) -> Task:
    task = tasks.create(db, by, TaskSpec(title=title, **kw))
    db.commit()
    return task


def test_only_the_private_chat_has_the_tools_and_the_rights_decide_which(
    client, fake_model, people
):
    member = set(offered(client, fake_model, NORA))
    assert {
        "tasks_to_do",
        "take_task",
        "finish_task",
        "hand_back_task",
        "move_task",
        "create_task",
        "confirm_task",
    } <= member
    assert "assign_task" not in member
    assert "assign_task" in offered(client, fake_model, BEA)
    room = offered(client, fake_model, NORA, direct=False)
    assert not {t for t in room if "task" in t}


def test_the_list_has_own_tasks_and_open_ones_due_first(client, fake_model, db, people):
    today = tasks.today(db)
    gate = new(db, people["bea"], "Fix the gate", due_on=today + timedelta(days=2))
    tasks.take(db, people["nora"], gate)
    new(db, people["bea"], "Oil the hinges")
    new(db, people["bea"], "Take out the trash", due_on=today + timedelta(days=1))
    sauna = new(db, people["bea"], "Clean the sauna")
    tasks.take(db, people["tom"], sauna)
    db.commit()
    read = use(client, fake_model, "tasks_to_do")
    assert f"Tasks the member has: #{gate.id} Fix the gate due" in read
    opened = read[read.index("Open tasks") :]
    assert opened.index("Take out the trash") < opened.index("Oil the hinges")
    assert "Clean the sauna" not in read  # Tom's


def test_only_the_first_few_are_shown(client, fake_model, db, people):
    for n in range(chat.SHOWN + 3):
        new(db, people["bea"], f"Chore {n}")
    assert "and 3 more on the Tasks page" in use(client, fake_model, "tasks_to_do")


def test_taking_and_finishing_happen_at_once(client, fake_model, db, people):
    wood = new(db, people["bea"], "Collect firewood")
    said = use(client, fake_model, "take_task", task="firewood")
    assert said.startswith("Done: the member has")
    db.expire_all()
    assert db.get(Task, wood.id).assigned_to == people["nora"].id
    assert use(client, fake_model, "finish_task", task="firewood").startswith("Marked as done")
    db.expire_all()
    assert db.get(Task, wood.id).done_by == people["nora"].id


def test_handing_back_makes_it_open_again(client, fake_model, db, people):
    gate = new(db, people["bea"], "Fix the gate")
    tasks.take(db, people["nora"], gate)
    db.commit()
    assert use(client, fake_model, "hand_back_task", task="the gate").startswith("Handed back")
    db.expire_all()
    assert db.get(Task, gate.id).is_open


def test_a_member_cannot_finish_or_hand_back_someone_elses(client, fake_model, db, people):
    sauna = new(db, people["bea"], "Clean the sauna")
    tasks.take(db, people["tom"], sauna)
    db.commit()
    assert use(client, fake_model, "finish_task", task="sauna") == en.TASK_CHAT_NONE_TO_PICK
    db.expire_all()
    assert not db.get(Task, sauna.id).is_done
    use(client, fake_model, "hand_back_task", task=f"#{sauna.id}")
    db.expire_all()
    assert db.get(Task, sauna.id).assigned_to == people["tom"].id


def test_only_the_creator_or_the_board_move_a_due_date(client, fake_model, db, people):
    """Whoever has a task can't move it: an urgent task stays urgent."""
    trash = new(db, people["nora"], "Take out the trash", due_on=tasks.today(db))
    tasks.take(db, people["tom"], trash)
    db.commit()
    sunday = (tasks.today(db) + timedelta(days=4)).isoformat()
    said = use(client, fake_model, "move_task", sender=TOM, task="trash", due=sunday)
    assert said == en.TASK_NOT_YOURS_TO_CHANGE
    db.expire_all()
    assert db.get(Task, trash.id).due_on == tasks.today(db)
    said = use(client, fake_model, "move_task", sender=BEA, task="trash", due=sunday)
    assert said.startswith("Moved")
    db.expire_all()
    assert db.get(Task, trash.id).due_on.isoformat() == sunday


def test_a_due_day_as_the_member_named_it(client, fake_model, db, people):
    """It is Wednesday 10 June 2026."""
    said = use(client, fake_model, "create_task", title="Fix the gate", due="friday")
    assert "12 June" in said
    trash = new(db, people["bea"], "Take out the trash", due_on=tasks.today(db))
    db.commit()
    use(client, fake_model, "move_task", sender=BEA, task="trash", due="monday next week")
    db.expire_all()
    assert db.get(Task, trash.id).due_on.isoformat() == "2026-06-15"


def test_when_two_tasks_could_be_meant_nothing_happens(client, fake_model, db, people):
    new(db, people["bea"], "Fix the gate")
    new(db, people["bea"], "Paint the gate")
    said = use(client, fake_model, "take_task", task="gate")
    assert "More than one task could be meant" in said
    assert db.scalar(select(Task).where(Task.assigned_to.is_not(None))) is None


def test_creating_waits_for_a_yes_in_a_later_message(client, fake_model, db, people):
    friday = tasks.today(db) + timedelta(days=3)
    said = use(client, fake_model, "create_task", title="Fix the gate", due=friday.isoformat())
    assert said.startswith("Not created yet")
    assert "Fix the gate" in said
    assert db.query(Task).count() == 0
    fake_model.steps.clear()
    fake_model.take(calls("create_task", title="Fix the gate"), calls("confirm_task"), says("."))
    post(client)
    assert "hasn't seen" in fake_model.tool_results()[-1]
    assert db.query(Task).count() == 0
    assert use(client, fake_model, "confirm_task").startswith("Created")
    task = db.query(Task).one()
    assert (task.title, task.created_by) == ("Fix the gate", people["nora"].id)
    assert db.scalar(select(ChatDraft)) is None


def test_only_the_board_creates_a_task_for_someone_else(client, fake_model, db, people):
    said = use(client, fake_model, "create_task", title="Sweep", for_whom="Tom")
    assert said == en.TASK_NOT_ASSIGNER
    assert db.scalar(select(ChatDraft)) is None
    said = use(client, fake_model, "create_task", sender=BEA, title="Sweep", for_whom="Tom")
    assert "for Tom" in said
    use(client, fake_model, "confirm_task", sender=BEA)
    assert db.query(Task).one().assigned_to == people["tom"].id


def test_assigning_waits_for_a_yes_and_needs_the_right(client, fake_model, db, people):
    trash = new(db, people["bea"], "Take out the trash")
    assert use(client, fake_model, "assign_task", sender=BEA, task="trash", to="Tom").startswith(
        "Not assigned yet"
    )
    db.expire_all()
    assert db.get(Task, trash.id).is_open
    assert use(client, fake_model, "confirm_task", sender=BEA).startswith("Assigned")
    db.expire_all()
    assert db.get(Task, trash.id).assigned_to == people["tom"].id
    assert "assign_task" not in offered(client, fake_model, NORA)
    # Not offered without the right, and refused in code all the same.
    assert chat.draft_assign(db, people["nora"], None, task="trash", to="Bea") == (
        en.TASK_NOT_ASSIGNER
    )


def test_unknown_people_and_past_days_change_nothing(client, fake_model, db, people):
    yesterday = tasks.today(db) - timedelta(days=1)
    assert "passed" in use(client, fake_model, "create_task", title="x", due=yesterday.isoformat())
    said = use(client, fake_model, "create_task", sender=BEA, title="x", for_whom="Zed")
    assert "No member is called Zed" in said
    assert db.scalar(select(ChatDraft)) is None


def test_look_up_says_who_does_a_task_in_any_chat(client, fake_model, db, people):
    sauna = new(db, people["bea"], "Clean the sauna")
    tasks.take(db, people["tom"], sauna)
    wood = new(db, people["bea"], "Collect firewood")
    db.commit()
    said = use(client, fake_model, "look_up", words="sauna")
    assert said == f"#{sauna.id} Clean the sauna: Tom has it."
    assert "nobody has it yet" in use(client, fake_model, "look_up", words="firewood")
    tasks.take(db, people["nora"], wood)
    tasks.mark_done(db, people["nora"], wood)
    db.commit()
    assert "done by Nora" in use(client, fake_model, "look_up", words="firewood")


def test_a_message_that_names_a_task_shows_it_and_others_show_nothing(
    client, fake_model, db, people
):
    wood = new(db, people["bea"], "Collect firewood")
    fake_model.take(says("Ok."))
    post(client, text="I'll collect the firewood")
    read = fake_model.seen[-1][-1].content
    assert read.startswith(en.ASSISTANT_KNOWN.split("{")[0])
    assert f"#{wood.id} Collect firewood: nobody has it yet." in read
    fake_model.take(says("Ok."))
    post(client, text="sounds good, I'm in")
    assert "Collect firewood" not in fake_model.seen[-1][-1].content
    fake_model.take(says("Ok."))
    post(client, direct=False, text="I'll collect the firewood")
    assert "Collect firewood" not in fake_model.seen[-1][-1].content


def test_a_short_answer_shows_the_task_commons_named_before(client, fake_model, db, people):
    wood = new(db, people["bea"], "Collect firewood")
    tasks.take(db, people["nora"], wood)
    db.commit()
    fake_model.take(says("Did you manage to collect the firewood?"))
    post(client, text="hi")
    fake_model.take(says("Ok."))
    post(client, text="done")
    assert f"#{wood.id} Collect firewood: Nora has it." in fake_model.seen[-1][-1].content


def test_a_task_is_found_by_its_number_whatever_follows(client, fake_model, db, people):
    wood = new(db, people["bea"], "Collect firewood")
    new(db, people["bea"], "Collect the mail")
    use(client, fake_model, "take_task", task=f"#{wood.id} Collect firewood (half a day)")
    db.expire_all()
    assert db.get(Task, wood.id).assigned_to == people["nora"].id


def test_writing_the_same_task_again_points_to_the_yes(client, fake_model, db, people):
    use(client, fake_model, "create_task", title="Fix the gate")
    said = use(client, fake_model, "create_task", title="Fix the gate")
    assert said.startswith("Not created")
    assert "confirm_task" in said
    assert db.query(Task).count() == 0
