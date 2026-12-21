"""A vote can lead to tasks.

Through the rules (app/tasks/tasks.py), the vote and task pages, the chat, and the
message to the proposer when a vote ends: a task can follow only from a vote with a
winning answer, one vote can lead to several, COMMONS never creates one by itself,
and with Voting switched off tasks work and show no vote.
"""

from __future__ import annotations

import re
from datetime import timedelta
from html import unescape

import pytest
from sqlalchemy import delete, func, select
from tests.conftest import INTERNAL_TOKEN, SERVER, VOTING, calls, says, sign_in

from app.base import features, members
from app.base.models import ConfigKV, RolePermission, utcnow
from app.i18n import en
from app.tasks import tasks
from app.tasks.models import Task
from app.tasks.permissions import CREATE_TASKS
from app.tasks.tasks import NotAllowed, TaskError, TaskSpec
from app.voting import governance
from app.voting.permissions import VOTE

ANNA, BEN, CARA = (f"@{n}:{SERVER}" for n in ("anna", "ben", "cara"))
ROOM = f"!dm:{SERVER}"
AUTH = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
FACTS = re.compile(r"What just happened, for [^:]+:\n(.*)\n\nWrite your message to", re.DOTALL)


@pytest.fixture
def people(db, log_signer):
    db.add(ConfigKV(key="voting", value_json=VOTING))
    made = {
        name: members.add_member(db, f"@{name}:{SERVER}", name.title(), (), signer=log_signer)
        for name in ("anna", "ben", "cara")
    }
    db.commit()
    return made


def ended(db, log_signer, people, *choices, question="Repaint the hall?"):
    """A vote Anna proposed; Anna, Ben and Cara choose option 1 (Yes) or 2 (No) in turn,
    and it closes once all have voted."""
    p = governance.open_proposal(
        db, people["anna"], question, ("Yes", "No"), days=3, signer=log_signer, channel="web"
    )
    db.commit()
    for who, position in zip(("anna", "ben", "cara"), choices, strict=True):
        governance.cast_vote(
            db, people[who], p.id, p.options[position - 1].id, signer=log_signer, channel="web"
        )
        db.commit()
    assert p.status == "closed"
    return p


@pytest.fixture
def decided(db, log_signer, people):
    return ended(db, log_signer, people, 1, 1, 2)


def tasks_of(db, p) -> list[str]:
    db.expire_all()
    return [t.title for t in tasks.for_vote(db, p.id)]


# --- the rules ------------------------------------------------------------------------


def test_a_task_can_follow_from_a_vote_with_a_winning_answer(db, people, decided):
    task = tasks.create(db, people["ben"], TaskSpec(title="Buy paint"), proposal_id=decided.id)
    db.commit()
    assert task.proposal_id == decided.id
    assert tasks.vote_question(db, task.proposal_id) == "Repaint the hall?"


def test_one_vote_can_lead_to_several_tasks(db, people, decided):
    for title in ("Buy paint", "Paint the hall"):
        tasks.create(db, people["ben"], TaskSpec(title=title), proposal_id=decided.id)
    db.commit()
    assert tasks_of(db, decided) == ["Buy paint", "Paint the hall"]


def test_a_no_is_a_winning_answer_too(db, log_signer, people):
    p = ended(db, log_signer, people, 2, 2, 1, question="Keep the old boiler?")
    assert tasks.may_follow(db, p.id)


def test_no_task_follows_from_a_vote_without_a_decision(db, log_signer, people):
    db.merge(ConfigKV(key="voting", value_json={**VOTING, "quorum_pct": 100}))
    db.commit()
    p = governance.open_proposal(
        db, people["anna"], "Repaint the hall?", ("Yes", "No"), days=3,
        signer=log_signer, channel="web",
    )  # fmt: skip
    db.commit()
    governance.close_if_due(db, p.id, signer=log_signer, now=p.closes_at)
    db.commit()
    assert p.status == "closed"
    assert not tasks.may_follow(db, p.id)
    with pytest.raises(TaskError, match="winning answer"):
        tasks.create(db, people["ben"], TaskSpec(title="Buy paint"), proposal_id=p.id)


def test_no_task_follows_from_an_open_or_cancelled_vote(db, log_signer, people):
    p = governance.open_proposal(
        db, people["anna"], "Repaint the hall?", ("Yes", "No"), days=3,
        signer=log_signer, channel="web",
    )  # fmt: skip
    db.commit()
    assert not tasks.may_follow(db, p.id)
    assert not tasks.may_follow(db, p.id + 1000)  # no such vote
    members.grant_role(db, people["cara"], "board", None, signer=log_signer, channel="web")
    governance.cancel_proposal(db, people["cara"], p.id, "Wrong", signer=log_signer, channel="web")
    db.commit()
    assert not tasks.may_follow(db, p.id)


def test_who_may_not_create_tasks_may_not_create_one_for_a_vote(
    client, fake_matrix, db, people, decided
):
    db.execute(delete(RolePermission).where(RolePermission.permission == CREATE_TASKS))
    db.commit()
    db.expire_all()
    with pytest.raises(NotAllowed):
        tasks.create(db, people["ben"], TaskSpec(title="Buy paint"), proposal_id=decided.id)
    db.rollback()
    signed_in(client, fake_matrix, BEN)
    assert en.TASKS_ADD_FOR_VOTE not in client.get(f"/proposals/{decided.id}").text


def test_closing_a_vote_never_creates_a_task(db, people, decided):
    assert db.scalar(select(func.count()).select_from(Task)) == 0


def test_with_voting_off_no_task_follows_from_a_vote(db, people, decided):
    task = tasks.create(db, people["ben"], TaskSpec(title="Buy paint"), proposal_id=decided.id)
    db.merge(ConfigKV(key=features.key("voting"), value_json=False))
    db.commit()
    assert tasks.vote_question(db, task.proposal_id) is None
    assert not tasks.may_follow(db, decided.id)
    with pytest.raises(TaskError):
        tasks.create(db, people["ben"], TaskSpec(title="Paint"), proposal_id=decided.id)


def test_the_data_download_has_the_vote(db, people, decided):
    tasks.create(db, people["ben"], TaskSpec(title="Buy paint"), proposal_id=decided.id)
    db.commit()
    (row,) = tasks.export(db, people["ben"])["tasks"]
    assert row["vote_id"] == decided.id


# --- the pages ------------------------------------------------------------------------


def signed_in(client, fake_matrix, who: str):
    client.cookies.clear()
    fake_matrix.user_id = who
    assert sign_in(client, fake_matrix).status_code == 303
    page = client.get("/tasks").text
    client.token = re.search(r'name="csrf_token" value="([0-9a-f]+)"', page).group(1)
    return client


def test_the_vote_page_offers_add_a_task_and_lists_them(client, fake_matrix, db, people, decided):
    signed_in(client, fake_matrix, BEN)
    page = unescape(client.get(f"/proposals/{decided.id}").text)
    assert en.TASKS_FROM_VOTE in page
    assert f'href="/tasks/new?vote={decided.id}"' in page
    form = unescape(client.get(f"/tasks/new?vote={decided.id}").text)
    assert en.TASK_FOLLOWS_VOTE.format(question="Repaint the hall?") in form
    data = {"csrf_token": client.token, "title": "Buy paint", "vote": str(decided.id)}
    r = client.post("/tasks", data=data, follow_redirects=False)
    assert r.status_code == 303
    assert tasks_of(db, decided) == ["Buy paint"]
    page = unescape(client.get(f"/proposals/{decided.id}").text)
    assert "Buy paint" in page
    (task,) = tasks.for_vote(db, decided.id)
    one = unescape(client.get(f"/tasks/{task.id}").text)
    assert f'href="/proposals/{decided.id}"' in one
    assert "Repaint the hall?" in one


def test_an_open_vote_offers_no_task(client, fake_matrix, db, log_signer, people):
    p = governance.open_proposal(
        db, people["anna"], "Repaint the hall?", ("Yes", "No"), days=3,
        signer=log_signer, channel="web",
    )  # fmt: skip
    db.commit()
    signed_in(client, fake_matrix, BEN)
    page = client.get(f"/proposals/{p.id}").text
    assert en.TASKS_FROM_VOTE not in page
    assert client.get(f"/tasks/new?vote={p.id}").status_code == 404
    data = {"csrf_token": client.token, "title": "Buy paint", "vote": str(p.id)}
    r = client.post("/tasks", data=data, follow_redirects=False)
    assert r.status_code == 400
    assert en.TASK_VOTE_UNDECIDED in unescape(r.text)
    assert tasks_of(db, p) == []


def test_with_tasks_off_the_vote_page_shows_none(client, fake_matrix, db, people, decided):
    db.merge(ConfigKV(key=features.key("tasks"), value_json=False))
    db.commit()
    signed_in(client, fake_matrix, BEN)
    page = client.get(f"/proposals/{decided.id}").text
    assert en.TASKS_FROM_VOTE not in page


def test_with_voting_off_the_task_page_shows_no_vote(client, fake_matrix, db, people, decided):
    task = tasks.create(db, people["ben"], TaskSpec(title="Buy paint"), proposal_id=decided.id)
    db.merge(ConfigKV(key=features.key("voting"), value_json=False))
    db.commit()
    signed_in(client, fake_matrix, BEN)
    page = client.get(f"/tasks/{task.id}").text
    assert "Buy paint" in page
    assert "/proposals/" not in page


# --- the chat -------------------------------------------------------------------------


def use(client, fake_model, tool: str, sender=BEN, **args) -> str:
    """The model calls `tool` once for `sender`; what the tool told the model."""
    fake_model.steps.clear()
    fake_model.take(calls(tool, **args), says("Done."))
    body = {"sender": sender, "room_id": ROOM, "text": "…", "direct": True, "history": []}
    r = client.post("/internal/assistant", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return fake_model.tool_results()[-1]


def test_in_chat_a_task_follows_from_a_vote_after_a_yes(client, fake_model, db, people, decided):
    said = use(client, fake_model, "create_task", title="Buy paint", vote=decided.id)
    assert f"vote #{decided.id}" in said
    assert "Repaint the hall?" in said
    assert tasks_of(db, decided) == []  # not before the member said yes
    said = use(client, fake_model, "confirm_task")
    assert said.startswith("Created:")
    assert tasks_of(db, decided) == ["Buy paint"]
    said = use(client, fake_model, "look_up", words="paint")
    assert f"It follows from vote #{decided.id}" in said


def test_in_chat_no_task_follows_from_an_open_vote(client, fake_model, db, log_signer, people):
    p = governance.open_proposal(
        db, people["anna"], "Repaint the hall?", ("Yes", "No"), days=3,
        signer=log_signer, channel="web",
    )  # fmt: skip
    db.commit()
    said = use(client, fake_model, "create_task", title="Buy paint", vote=p.id)
    assert said == en.TASK_VOTE_UNDECIDED


# --- the message to the proposer ------------------------------------------------------


def closed_facts(client) -> dict[str, str]:
    """The facts of each waiting vote.closed message, by recipient."""
    model = client.app.state.assistant._model
    r = client.get("/internal/notifications", headers=AUTH)
    found = {}
    for i in r.json()["items"]:
        model.take(says("…"))
        client.post(f"/internal/notifications/{i['id']}/text", json={}, headers=AUTH)
        facts = FACTS.search(model.seen[-1][-1].content).group(1)
        if re.search(r"Vote #\d+ closed", facts):
            found.update(dict.fromkeys(i["recipients"], facts))
    return found


def test_the_proposer_is_asked_what_follows(client, db, people, decided):
    facts = closed_facts(client)
    asks = en.VOTE_MSG_WHAT_FOLLOWS.format(id=decided.id)
    assert asks in facts[ANNA]
    assert asks not in facts[BEN]
    assert asks not in facts[CARA]


def past(db, log_signer, people):
    """A vote Anna opened four days ago, so it ended yesterday."""
    p = governance.open_proposal(
        db, people["anna"], "Repaint the hall?", ("Yes", "No"), days=3,
        signer=log_signer, channel="web", now=utcnow() - timedelta(days=4),
    )  # fmt: skip
    db.commit()
    return p


def test_without_a_decision_the_proposer_is_not_asked(client, db, log_signer, people):
    db.merge(ConfigKV(key="voting", value_json={**VOTING, "quorum_pct": 100}))
    db.commit()
    p = past(db, log_signer, people)
    governance.close_if_due(db, p.id, signer=log_signer)
    db.commit()
    facts = closed_facts(client)
    assert en.VOTE_MSG_WHAT_FOLLOWS.format(id=p.id) not in facts[ANNA]


def test_with_tasks_off_the_proposer_is_not_asked(client, db, people, decided):
    db.merge(ConfigKV(key=features.key("tasks"), value_json=False))
    db.commit()
    facts = closed_facts(client)
    assert en.VOTE_MSG_WHAT_FOLLOWS.format(id=decided.id) not in facts[ANNA]


def test_the_proposer_hears_the_result_without_the_right_to_vote(client, db, log_signer, people):
    """Nobody may vote any more when the vote ends, yet the proposer still hears."""
    p = past(db, log_signer, people)
    db.execute(delete(RolePermission).where(RolePermission.permission == VOTE))
    db.commit()
    db.expire_all()
    governance.close_if_due(db, p.id, signer=log_signer)
    db.commit()
    assert list(closed_facts(client)) == [ANNA]
