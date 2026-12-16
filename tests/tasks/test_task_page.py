"""The Tasks page: the list in three parts, one tap to take or finish, the form, the
page of one task, and the board. Who may call which route is in
tests/test_authz_matrix.py; here, what each person sees and can do.
"""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from tests.conftest import SERVER, sign_in

from app.base import members
from app.resources import categories
from app.tasks import tasks
from app.tasks.models import Task
from app.tasks.tasks import TaskSpec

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


def signed_in(client, fake_matrix, who: str):
    client.cookies.clear()
    fake_matrix.user_id = who
    assert sign_in(client, fake_matrix).status_code == 303
    page = client.get("/tasks").text
    client.token = re.search(r'name="csrf_token" value="([0-9a-f]+)"', page).group(1)
    return client


def post(client, url, data=None):
    return client.post(
        url, data={**(data or {}), "csrf_token": client.token}, follow_redirects=False
    )


def section(page: str, heading: str) -> str:
    """The part of the page under one heading, up to the next."""
    start = page.index(f">{heading}</h2>")
    end = page.find("</section>", start)
    return page[start:end]


def test_done_when_one_creates_another_takes_and_finishes_and_everyone_sees_who(
    client, fake_matrix, db, people
):
    signed_in(client, fake_matrix, NORA)
    r = post(client, "/tasks", {"title": "Fix the gate"})
    assert r.status_code == 303
    task = db.query(Task).one()
    assert (task.title, task.created_by, task.assigned_to) == (
        "Fix the gate",
        people["nora"].id,
        None,
    )

    signed_in(client, fake_matrix, TOM)
    assert "I&#39;ll do it" in section(client.get("/tasks").text, "Open tasks")
    assert post(client, f"/tasks/{task.id}/take").status_code == 303
    mine = section(client.get("/tasks").text, "Your tasks")
    assert "Fix the gate" in mine
    assert post(client, f"/tasks/{task.id}/done").status_code == 303

    signed_in(client, fake_matrix, BEA)
    done = section(client.get("/tasks").text, "Done lately")
    assert "Fix the gate" in done
    assert "done by tom" in done.lower()


def test_the_list_shows_who_has_it_the_due_day_the_resource_and_overdue(
    client, fake_matrix, db, people
):
    water = categories.create(
        db, categories.CategorySpec(slug="water", name="Water", unit="l", kind="stock")
    )
    late = tasks.create(
        db, people["bea"],
        TaskSpec(title="Fill the tank", due_on=tasks.today(db) - timedelta(days=1),
                 resource_id=water.id, size="hour"),
    )  # fmt: skip
    tasks.assign(db, people["bea"], late, people["tom"])
    db.commit()
    signed_in(client, fake_matrix, NORA)
    line = section(client.get("/tasks").text, "Open tasks")
    assert "Tom has it" in line
    assert "Water" in line
    assert "under an hour" in line
    assert "overdue" in line
    assert "I&#39;ll do it" not in line  # Tom has it
    assert ">Done<" not in line  # and it isn't Nora's


def test_only_the_title_is_needed_and_only_the_board_sees_who_does_it(
    client, fake_matrix, db, people
):
    signed_in(client, fake_matrix, NORA)
    form = client.get("/tasks/new").text
    assert 'name="to"' not in form
    r = post(client, "/tasks", {"title": "  "})
    assert r.status_code == 400
    assert "a few words" in r.text
    r = post(client, "/tasks", {"title": "Sweep", "to": str(people["tom"].id)})
    assert r.status_code == 403
    assert db.query(Task).count() == 0

    signed_in(client, fake_matrix, BEA)
    assert 'name="to"' in client.get("/tasks/new").text
    r = post(client, "/tasks", {"title": "Sweep", "due_on": "2027-01-15", "size": "half_day",
                                "to": str(people["tom"].id)})  # fmt: skip
    assert r.status_code == 303
    task = db.query(Task).one()
    assert (task.assigned_to, task.size, str(task.due_on)) == (
        people["tom"].id, "half_day", "2027-01-15"
    )  # fmt: skip
    r = post(client, "/tasks", {"title": "x", "due_on": "next week", "size": "a year"})
    assert r.status_code == 400
    assert "Write the day as a date" in r.text


def test_the_page_of_one_task_offers_what_the_member_may(client, fake_matrix, db, people):
    task = tasks.create(db, people["nora"], TaskSpec(title="Paint the door"))
    db.commit()
    signed_in(client, fake_matrix, TOM)
    page = client.get(f"/tasks/{task.id}").text
    assert "Change the task" not in page
    assert "Cancel the task" not in page
    signed_in(client, fake_matrix, NORA)
    page = client.get(f"/tasks/{task.id}").text
    assert "Change the task" in page
    assert "Created by Nora" in page
    r = post(client, f"/tasks/{task.id}", {"title": "Paint the blue door"})
    assert r.status_code == 303
    db.expire_all()
    assert db.get(Task, task.id).title == "Paint the blue door"
    assert post(client, f"/tasks/{task.id}/take").status_code == 303
    assert "Hand it back" in client.get(f"/tasks/{task.id}").text
    assert post(client, f"/tasks/{task.id}/hand-back").status_code == 303
    assert post(client, f"/tasks/{task.id}/cancel").status_code == 303
    db.expire_all()
    assert db.get(Task, task.id).is_cancelled
    assert "cancelled" in client.get(f"/tasks/{task.id}").text


def test_done_can_be_undone_by_who_marked_it(client, fake_matrix, db, people):
    task = tasks.create(db, people["bea"], TaskSpec(title="Stack wood"))
    tasks.take(db, people["tom"], task)
    db.commit()
    signed_in(client, fake_matrix, TOM)
    post(client, f"/tasks/{task.id}/done")
    assert "Not done after all" in client.get(f"/tasks/{task.id}").text
    assert post(client, f"/tasks/{task.id}/reopen").status_code == 303
    db.expire_all()
    assert db.get(Task, task.id).is_assigned


def test_someone_quicker_is_named_on_the_list(client, fake_matrix, db, people):
    task = tasks.create(db, people["bea"], TaskSpec(title="Take out the trash"))
    db.commit()
    signed_in(client, fake_matrix, NORA)
    tasks.take(db, people["tom"], task)
    db.commit()
    r = post(client, f"/tasks/{task.id}/take")
    assert r.status_code == 409
    assert "Tom has this task already." in r.text


def test_the_board_shows_how_many_are_open_and_the_next_due(client, fake_matrix, db, people):
    signed_in(client, fake_matrix, NORA)
    assert "Nothing to do right now." in client.get("/").text
    soon = tasks.today(db) + timedelta(days=2)
    tasks.create(db, people["bea"], TaskSpec(title="Clean the sauna", due_on=soon))
    tasks.create(db, people["bea"], TaskSpec(title="Oil the hinges"))
    db.commit()
    board = client.get("/").text
    assert "2 open" in board
    assert "Clean the sauna" in board


def test_the_pages_work_without_javascript(client, fake_matrix, db, people):
    """Every action is a plain form that posts and redirects; nothing needs a script."""
    task = tasks.create(db, people["nora"], TaskSpec(title="x"))
    db.commit()
    signed_in(client, fake_matrix, NORA)
    for url in ("/tasks", "/tasks/new", f"/tasks/{task.id}"):
        page = client.get(url).text
        main = page[page.index("<main") :]
        assert "hx-" not in main
        assert 'name="viewport"' in page
        assert re.findall(r"<form ([^>]*)>", main)
        assert all('method="post"' in f for f in re.findall(r"<form ([^>]*)>", main))
