"""The task and its rules.

Who may create, take, give, hand back, finish, change and cancel a task, through the
whole table of the issue for a member, a board member, an admin and a visitor (who
has none of the rights); that the rights are the roles', not their names; that a
task's state follows from its columns; that it is cancelled, never deleted; that a
done task is reopened only by who marked it, on the same day; that of two people
taking one task at the same moment one gets it and the other is told who; and that
each change publishes an event once committed.
"""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from tests.conftest import SERVER

from app.base import events, members
from app.base.models import RolePermission, User, utcnow
from app.tasks import tasks
from app.tasks.models import Task
from app.tasks.permissions import ASSIGN_TASKS, CREATE_TASKS
from app.tasks.tasks import NotAllowed, TaskError, TaskSpec


@pytest.fixture
def people(db, log_signer):
    """Nora and Tom are members, Bea is on the board, Ada is an admin, Vic a visitor."""
    made = {
        "nora": members.add_member(db, f"@nora:{SERVER}", "Nora", signer=log_signer),
        "tom": members.add_member(db, f"@tom:{SERVER}", "Tom", signer=log_signer),
        "bea": members.add_member(db, f"@bea:{SERVER}", "Bea", ("board",), signer=log_signer),
        "ada": members.add_member(db, f"@ada:{SERVER}", "Ada", ("admin",), signer=log_signer),
        "vic": members.add_member(db, f"@vic:{SERVER}", "Vic", first_role="visitor"),
    }
    db.commit()
    return made


def new(db, by: User | None, title: str = "Collect firewood") -> Task:
    task = tasks.create(db, by, TaskSpec(title=title, size="half_day"))
    db.commit()
    return task


def refused(fn, *args, **kwargs) -> bool:
    try:
        fn(*args, **kwargs)
    except NotAllowed:
        return True
    return False


# --- the table of the issue ------------------------------------------------------------


@pytest.mark.parametrize(
    ("who", "may"),
    [("nora", True), ("bea", True), ("ada", True), ("vic", False)],
)
def test_who_creates_a_task(db, people, who, may):
    done = not refused(tasks.create, db, people[who], TaskSpec(title="Sweep the barn"))
    assert done == may


@pytest.mark.parametrize(
    ("who", "may"),
    [("nora", True), ("bea", True), ("ada", True), ("vic", False)],
)
def test_who_takes_an_open_task(db, people, who, may):
    task = new(db, people["tom"])
    assert (not refused(tasks.take, db, people[who], task)) == may
    assert (task.assigned_to == people[who].id) == may


@pytest.mark.parametrize(
    ("who", "may"),
    [("nora", False), ("bea", True), ("ada", True), ("vic", False)],
)
def test_who_gives_a_task_to_someone_else(db, people, who, may):
    task = new(db, people["bea"])
    assert (not refused(tasks.assign, db, people[who], task, people["tom"])) == may
    assert (task.assigned_to == people["tom"].id) == may


@pytest.mark.parametrize(
    ("who", "may"),
    [("tom", True), ("nora", False), ("bea", True), ("ada", True), ("vic", False)],
)
def test_who_hands_back_toms_task(db, people, who, may):
    task = new(db, people["bea"])
    tasks.take(db, people["tom"], task)
    assert (not refused(tasks.hand_back, db, people[who], task)) == may
    assert (task.assigned_to is None) == may


@pytest.mark.parametrize(
    ("who", "may"),
    [("tom", True), ("nora", False), ("bea", True), ("ada", True), ("vic", False)],
)
def test_who_marks_toms_task_done(db, people, who, may):
    task = new(db, people["bea"])
    tasks.take(db, people["tom"], task)
    assert (not refused(tasks.mark_done, db, people[who], task)) == may
    assert task.is_done == may


@pytest.mark.parametrize(
    ("who", "may"),
    [("nora", True), ("tom", False), ("bea", True), ("ada", True), ("vic", False)],
)
def test_who_changes_or_cancels_noras_open_task(db, people, who, may):
    task = new(db, people["nora"])
    spec = TaskSpec(title="Collect firewood by the lake")
    assert (not refused(tasks.change, db, people[who], task, spec)) == may
    assert (not refused(tasks.cancel, db, people[who], task)) == may
    assert task.is_cancelled == may


def test_the_creator_cannot_change_it_once_someone_else_has_it(db, people):
    task = new(db, people["nora"])
    tasks.take(db, people["nora"], task)
    tasks.change(db, people["nora"], task, TaskSpec(title="Still mine"))
    tasks.hand_back(db, people["nora"], task)
    tasks.take(db, people["tom"], task)
    assert refused(tasks.change, db, people["nora"], task, TaskSpec(title="Not mine now"))
    assert refused(tasks.cancel, db, people["nora"], task)
    tasks.cancel(db, people["bea"], task)
    assert task.is_cancelled


def test_a_deactivated_member_does_nothing(db, people, log_signer):
    task = new(db, people["bea"])
    tasks.take(db, people["tom"], task)
    members.deactivate(db, people["tom"], signer=log_signer, channel="cli")
    assert refused(tasks.mark_done, db, people["tom"], task)
    assert refused(tasks.create, db, people["tom"], TaskSpec(title="x"))
    with pytest.raises(TaskError, match="deactivated"):
        tasks.assign(db, people["bea"], new(db, people["bea"]), people["tom"])


# --- the rights are the roles' --------------------------------------------------------------


def test_the_rights_belong_to_the_roles_not_their_names(db, people):
    db.execute(delete(RolePermission).where(RolePermission.permission == CREATE_TASKS))
    db.add_all(
        RolePermission(role_id=r.role_id, permission=ASSIGN_TASKS) for r in people["nora"].roles
    )
    db.commit()
    db.expire_all()
    assert refused(tasks.create, db, people["bea"], TaskSpec(title="x"))
    task = tasks.create(db, None, TaskSpec(title="From the forecast"))
    tasks.assign(db, people["nora"], task, people["tom"])
    assert task.assigned_to == people["tom"].id


# --- state, cancelling, reopening -----------------------------------------------------------


def test_the_state_follows_from_the_columns(db, people):
    task = new(db, people["nora"])
    assert task.is_open
    tasks.take(db, people["tom"], task)
    assert (task.is_open, task.is_assigned) == (False, True)
    tasks.mark_done(db, people["tom"], task)
    assert (task.is_assigned, task.is_done) == (False, True)
    assert "state" not in Task.__table__.columns


def test_a_cancelled_or_done_task_stays_and_nothing_more_happens_to_it(db, people):
    task = new(db, people["nora"])
    tasks.cancel(db, people["nora"], task)
    db.commit()
    assert db.get(Task, task.id) is not None
    with pytest.raises(TaskError, match="cancelled"):
        tasks.take(db, people["tom"], task)
    done = new(db, people["nora"])
    tasks.mark_done(db, people["bea"], done)
    with pytest.raises(TaskError, match="done already"):
        tasks.cancel(db, people["bea"], done)


def test_the_database_refuses_done_and_cancelled_at_once(db, people):
    task = new(db, people["nora"])
    task.done_at = task.cancelled_at = utcnow()
    task.done_by = task.cancelled_by = people["nora"].id
    with pytest.raises(IntegrityError):
        db.commit()


def test_only_who_marked_it_done_reopens_it_and_only_that_day(db, people):
    task = new(db, people["nora"])
    tasks.take(db, people["tom"], task)
    tasks.mark_done(db, people["tom"], task)
    assert refused(tasks.reopen, db, people["bea"], task)
    tasks.reopen(db, people["tom"], task)
    assert task.is_assigned
    tasks.mark_done(db, people["tom"], task)
    with pytest.raises(TaskError, match="only on the day"):
        tasks.reopen(db, people["tom"], task, now=utcnow() + timedelta(days=1))


def test_a_title_is_needed_and_the_size_is_one_of_three(db, people):
    with pytest.raises(TaskError, match="a few words"):
        tasks.create(db, people["nora"], TaskSpec(title="   "))
    with pytest.raises(TaskError, match="size"):
        tasks.create(db, people["nora"], TaskSpec(title="x", size="a week"))


# --- two at the same moment --------------------------------------------------------------


def test_of_two_taking_the_same_task_one_gets_it_the_other_is_told_who(db, people, app):
    task = new(db, people["bea"])
    sm = app.state.sessionmaker
    both_locked = threading.Barrier(2, timeout=10)
    results: dict[str, str] = {}

    def take_as(name: str) -> None:
        with sm() as s:
            member = s.get(User, people[name].id)
            found = s.get(Task, task.id)
            both_locked.wait()
            try:
                tasks.take(s, member, found)
                s.commit()
                results[name] = "took it"
            except tasks.Taken as e:
                s.rollback()
                results[name] = str(e)

    threads = [threading.Thread(target=take_as, args=(n,)) for n in ("nora", "tom")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results.values())[1] == "took it"
    db.expire_all()
    winner = db.get(Task, task.id).assignee.display_name
    loser = next(r for r in results.values() if r != "took it")
    assert loser == f"{winner} has this task already."


# --- events ----------------------------------------------------------------------------


def test_each_change_publishes_an_event_once_committed(db, people):
    heard: list[str] = []
    stop = events.subscribe(lambda e: heard.append(e.kind) if e.kind.startswith("task.") else None)
    try:
        task = tasks.create(db, people["nora"], TaskSpec(title="Fix the gate"))
        assert heard == []  # nothing before the commit
        db.commit()
        tasks.assign(db, people["bea"], task, people["tom"])
        tasks.mark_done(db, people["tom"], task)
        db.commit()
        other = new(db, people["nora"])
        tasks.cancel(db, people["nora"], other)
        db.rollback()  # a rollback is never heard
        tasks.cancel(db, people["nora"], other)
        db.commit()
    finally:
        stop()
    assert heard == ["task.created", "task.assigned", "task.done", "task.created", "task.cancelled"]


def test_the_tasks_are_in_the_members_data_download(db, people):
    task = new(db, people["nora"])
    tasks.take(db, people["tom"], task)
    db.commit()
    assert [t["title"] for t in tasks.export(db, people["nora"])["tasks"]] == ["Collect firewood"]
    assert tasks.export(db, people["tom"])["tasks"][0]["mine"] is True
    assert tasks.export(db, people["bea"])["tasks"] == []
