"""A yes is to the last thing COMMONS wrote: after a newer message from COMMONS, a draft
is only used when the member names it, replies to it, or is asked about it again."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import select
from tests.conftest import INTERNAL_TOKEN, SERVER, VOTING, calls, says

from app.base import chat_memory, members
from app.base.models import ChatDraft, ConfigKV, utcnow
from app.i18n import en
from app.tasks.models import Task
from app.voting.models import Proposal

NORA = f"@nora:{SERVER}"
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
# What is drafted, what confirms it, and what it makes.
VOTE = ("draft_vote", {"question": "Paint the barn red?"}, "open_vote", Proposal)
TASK = ("create_task", {"title": "Oil the barn door"}, "confirm_task", Task)


@pytest.fixture
def nora(db, log_signer):
    db.add(ConfigKV(key="voting", value_json=VOTING))
    member = members.add_member(db, NORA, "Nora", (), signer=log_signer)
    db.commit()
    return member


def write(client, fake_model, text, tool, quoted="", **args) -> str:
    """Nora writes and the model calls `tool`; what the tool told it."""
    fake_model.steps.clear()
    fake_model.take(calls(tool, **args), says("Done."))
    body = {"sender": NORA, "room_id": f"!dm:{SERVER}", "text": text, "direct": True}
    r = client.post("/internal/assistant", json=body | {"quoted": quoted}, headers=AUTH)
    assert r.status_code == 200, r.text
    return fake_model.tool_results()[-1]


def commons_writes(db, member) -> None:
    """COMMONS sends Nora something she didn't ask for."""
    turn = [HumanMessage("A new vote is open."), AIMessage("Repaint the kitchen? Yes or No?")]
    chat_memory.remember(db, chat_memory.private_thread(member), None, turn, utcnow())
    db.commit()


def made(db, model) -> int:
    db.expire_all()
    return len(db.scalars(select(model)).all())


@pytest.mark.parametrize("draft", [VOTE, TASK], ids=["vote", "task"])
def test_a_yes_after_a_newer_message_asks_which_one(client, db, nora, fake_model, draft):
    tool, args, confirm, model = draft
    write(client, fake_model, "let's do it", tool, **args)
    commons_writes(db, nora)
    said = write(client, fake_model, "Yes", confirm)
    assert said.startswith("Nothing")
    assert "barn" in said  # what COMMONS asks about
    assert made(db, model) == 0
    # Asked about it, a yes is to that.
    write(client, fake_model, "Yes", confirm)
    assert made(db, model) == 1


@pytest.mark.parametrize("draft", [VOTE, TASK], ids=["vote", "task"])
def test_it_does_not_happen_in_the_message_that_asks(client, db, nora, fake_model, draft):
    tool, args, confirm, model = draft
    write(client, fake_model, "let's do it", tool, **args)
    commons_writes(db, nora)
    fake_model.steps.clear()
    fake_model.take(calls(confirm), calls(confirm), says("Done."))
    body = {"sender": NORA, "room_id": f"!dm:{SERVER}", "text": "Yes", "direct": True}
    client.post("/internal/assistant", json=body, headers=AUTH)
    assert "hasn't seen" in fake_model.tool_results()[-1]
    assert made(db, model) == 0


@pytest.mark.parametrize("draft", [VOTE, TASK], ids=["vote", "task"])
@pytest.mark.parametrize(
    ("text", "quoted"),
    [("yes, the one about the barn", ""), ("Yes", "I wrote down: the barn. Is that right?")],
    ids=["names it", "replies to it"],
)
def test_naming_it_or_replying_to_it_is_enough(
    client, db, nora, fake_model, draft, text, quoted
):  # fmt: skip
    tool, args, confirm, model = draft
    write(client, fake_model, "let's do it", tool, **args)
    commons_writes(db, nora)
    write(client, fake_model, text, confirm, quoted=quoted)
    assert made(db, model) == 1


def test_what_was_written_before_the_draft_or_to_someone_else_does_not_count(
    client, db, nora, fake_model, log_signer
):
    commons_writes(db, nora)
    write(client, fake_model, "let's do it", "create_task", title="Oil the barn door")
    ben = members.add_member(db, f"@ben:{SERVER}", "Ben", (), signer=log_signer)
    commons_writes(db, ben)
    write(client, fake_model, "Yes", "confirm_task")
    assert made(db, Task) == 1


def test_a_task_for_someone_asks_too(client, db, nora, fake_model, log_signer):
    members.grant_role(db, nora, "board", None, signer=log_signer, channel="web")
    db.add(Task(title="Take out the trash", created_by=nora.id))
    db.commit()
    write(client, fake_model, "Nora takes the trash", "assign_task", task="trash", to="Nora")
    commons_writes(db, nora)
    said = write(client, fake_model, "Yes", "confirm_task")
    assert "Take out the trash" in said
    assert "Nora" in said
    db.expire_all()
    assert db.scalars(select(Task)).one().is_open
    assert db.scalar(select(ChatDraft)) is not None


def test_a_task_that_is_gone_is_not_asked_about(client, db, nora, fake_model, log_signer):
    members.grant_role(db, nora, "board", None, signer=log_signer, channel="web")
    task = Task(title="Take out the trash", created_by=nora.id)
    db.add(task)
    db.commit()
    write(client, fake_model, "Nora takes the trash", "assign_task", task="trash", to="Nora")
    db.delete(task)
    commons_writes(db, nora)
    assert write(client, fake_model, "Yes", "confirm_task") == en.TASK_CHAT_GONE
