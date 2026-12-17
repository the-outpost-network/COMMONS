"""What COMMONS tells people about tasks: who hears of a change, the reminders,
and that a reminder no longer news is dropped when it goes out."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import select
from tests.conftest import SERVER

from app.base import community, members
from app.notifications import outbox
from app.notifications.models import Notification
from app.tasks import messages, tasks
from app.tasks.models import Task
from app.tasks.tasks import TaskSpec

NORA, TOM, BEA = (f"@{n}:{SERVER}" for n in ("nora", "tom", "bea"))
TODAY = date(2027, 3, 10)


@pytest.fixture
def people(db, log_signer):
    made = {
        "nora": members.add_member(db, NORA, "Nora", signer=log_signer),
        "tom": members.add_member(db, TOM, "Tom", signer=log_signer),
        "bea": members.add_member(db, BEA, "Bea", ("board",), signer=log_signer),
    }
    db.commit()
    return made


def at(db, day: date, hour: int = 12) -> datetime:
    return datetime.combine(day, time(hour), community.timezone(db))


def new(db, by, title="Collect firewood", **kw) -> Task:
    task = tasks.create(db, by, TaskSpec(title=title, **kw))
    db.commit()
    return task


def private(db, kind: str | None = None) -> list[tuple[str, int]]:
    """(kind, user id) of every private message queued, oldest first."""
    q = select(Notification).where(Notification.user_id.is_not(None)).order_by(Notification.id)
    if kind is not None:
        q = q.where(Notification.kind == kind)
    return [(n.kind, n.user_id) for n in db.scalars(q)]


def room(db) -> list[str]:
    q = select(Notification).where(Notification.user_id.is_(None)).order_by(Notification.id)
    return [n.kind for n in db.scalars(q) if n.kind.startswith("task.")]


def facts(db, kind: str) -> str | None:
    """The facts COMMONS would get for the newest message of `kind`, or None: dropped."""
    n = db.scalars(select(Notification).where(Notification.kind == kind).order_by(
        Notification.id.desc())).first()  # fmt: skip
    made = messages.MESSAGES[kind](db, n, at(db, TODAY), community.timezone(db))
    return made.get("facts") if made else None


# --- after a change ------------------------------------------------------------------


def test_someone_given_a_task_is_told_who_gave_it(db, people):
    task = new(db, people["bea"])
    tasks.assign(db, people["bea"], task, people["tom"])
    db.commit()
    assert private(db) == [(tasks.YOURS, people["tom"].id)]
    assert "Bea gave them a task" in facts(db, tasks.YOURS)


def test_nobody_is_told_what_they_did_themselves(db, people):
    task = new(db, people["nora"])
    tasks.take(db, people["nora"], task)
    db.commit()
    tasks.mark_done(db, people["nora"], task)
    db.commit()
    assert private(db) == []


def test_a_task_handed_back_is_told_to_whoever_gave_it(db, people):
    task = new(db, people["nora"])
    tasks.assign(db, people["bea"], task, people["tom"])
    db.commit()
    tasks.hand_back(db, people["tom"], task)
    db.commit()
    assert private(db, tasks.HANDED_BACK) == [(tasks.HANDED_BACK, people["bea"].id)]
    assert "open for anyone" in facts(db, tasks.HANDED_BACK)


def test_a_task_someone_took_and_handed_back_is_told_to_its_creator(db, people):
    task = new(db, people["nora"])
    tasks.take(db, people["tom"], task)
    db.commit()
    tasks.hand_back(db, people["tom"], task)
    db.commit()
    assert private(db) == [(tasks.HANDED_BACK, people["nora"].id)]


def test_a_finished_task_is_told_to_whoever_gave_it_and_the_room(db, people):
    task = new(db, people["nora"])
    tasks.take(db, people["tom"], task)
    db.commit()
    tasks.mark_done(db, people["tom"], task)
    db.commit()
    assert private(db) == [(tasks.FINISHED, people["nora"].id)]
    assert "Tom marked the task" in facts(db, tasks.FINISHED)
    assert room(db) == ["task.created", "task.done"]


def test_done_undone_before_it_goes_out_says_nothing(db, people):
    task = new(db, people["nora"])
    tasks.take(db, people["tom"], task)
    tasks.mark_done(db, people["tom"], task)
    db.commit()
    tasks.reopen(db, people["tom"], task)
    db.commit()
    assert facts(db, tasks.FINISHED) is None


def test_the_room_hears_of_an_open_task_once_and_not_of_one_given_at_once(db, people):
    task = new(db, people["nora"])
    tasks.change(db, people["nora"], task, TaskSpec(title="Collect dry firewood"))
    db.commit()
    assert room(db) == ["task.created"]
    given = tasks.create(db, people["bea"], TaskSpec(title="Fix the gate"))
    tasks.assign(db, people["bea"], given, people["tom"])
    db.commit()
    assert room(db) == ["task.created"]


def test_a_task_given_to_someone_else_meanwhile_drops_the_message(db, people):
    task = new(db, people["nora"])
    tasks.assign(db, people["bea"], task, people["tom"])
    tasks.assign(db, people["bea"], task, people["nora"])
    db.commit()
    tom_message = db.scalars(
        select(Notification).where(
            Notification.user_id == people["tom"].id, Notification.kind == tasks.YOURS
        )
    ).one()
    made = messages.yours(db, tom_message, at(db, TODAY), community.timezone(db))
    assert made is outbox.DROP


def test_whoever_has_a_task_hears_when_someone_else_changes_it(db, people):
    task = new(db, people["nora"], due_on=TODAY + timedelta(days=3))
    tasks.assign(db, people["bea"], task, people["tom"])
    db.commit()
    db.query(Notification).delete()
    later = TaskSpec(title="Collect dry firewood", due_on=TODAY + timedelta(days=5))
    tasks.change(db, people["bea"], task, later)
    tasks.change(db, people["bea"], task, later)  # nothing changed: nothing to say
    db.commit()
    assert private(db) == [(tasks.CHANGED, people["tom"].id)]
    said = facts(db, tasks.CHANGED)
    assert "Before, it was: Collect firewood due" in said
    assert f"Now it is: #{task.id} Collect dry firewood" in said


def test_a_cancelled_task_is_told_to_whoever_has_it_and_its_creator(db, people):
    task = new(db, people["nora"])
    tasks.take(db, people["tom"], task)
    db.commit()
    db.query(Notification).delete()
    tasks.cancel(db, people["bea"], task)
    db.commit()
    told = {user for kind, user in private(db, tasks.CANCELLED)}
    assert told == {people["tom"].id, people["nora"].id}
    assert "Bea cancelled the task" in facts(db, tasks.CANCELLED)


def test_someone_a_task_is_taken_from_is_told(db, people):
    task = new(db, people["bea"])
    tasks.take(db, people["tom"], task)
    db.commit()
    db.query(Notification).delete()
    tasks.assign(db, people["bea"], task, people["nora"])
    db.commit()
    assert private(db) == [
        (tasks.TAKEN_AWAY, people["tom"].id),
        (tasks.YOURS, people["nora"].id),
    ]
    assert "Nora has it now" in facts(db, tasks.TAKEN_AWAY)


def test_the_board_handing_back_someones_task_tells_them_and_the_creator(db, people):
    task = new(db, people["nora"])
    tasks.take(db, people["tom"], task)
    db.commit()
    db.query(Notification).delete()
    tasks.hand_back(db, people["bea"], task)
    db.commit()
    assert private(db) == [
        (tasks.HANDED_BACK, people["nora"].id),
        (tasks.TAKEN_AWAY, people["tom"].id),
    ]
    assert "which Tom had" in facts(db, tasks.HANDED_BACK)


def test_done_and_undone_by_the_board_is_told_to_whoever_has_it(db, people):
    task = new(db, people["nora"])
    tasks.take(db, people["tom"], task)
    db.commit()
    db.query(Notification).delete()
    tasks.mark_done(db, people["bea"], task)
    db.commit()
    told = {user for kind, user in private(db, tasks.FINISHED)}
    assert told == {people["tom"].id, people["nora"].id}
    tasks.reopen(db, people["bea"], task)
    db.commit()
    assert private(db, tasks.REOPENED) == [(tasks.REOPENED, people["tom"].id)]
    assert "not done after all" in facts(db, tasks.REOPENED)


# --- reminders -----------------------------------------------------------------------


def given(db, people, due_on=TODAY + timedelta(days=1)) -> Task:
    """Bea gives Tom a task."""
    task = new(db, people["bea"], due_on=due_on)
    tasks.assign(db, people["bea"], task, people["tom"])
    db.commit()
    db.query(Notification).delete()
    db.commit()
    return task


def test_reminders_before_and_after_the_due_date_then_silence(db, people):
    task = given(db, people)
    due = task.due_on
    for day in range(-3, 6):
        messages.queue_due(db, at(db, due + timedelta(days=day)))
        messages.queue_due(db, at(db, due + timedelta(days=day), 20))
    tom, bea = people["tom"].id, people["bea"].id
    assert private(db) == [
        (messages.DUE_TOMORROW, tom),
        (messages.OVERDUE, tom),
        (messages.OVERDUE_TO_GIVER, bea),
    ]
    assert "due tomorrow" in facts(db, messages.DUE_TOMORROW)
    assert "won't again" in facts(db, messages.OVERDUE_TO_GIVER)


def test_a_task_nobody_has_gets_no_reminder(db, people):
    new(db, people["bea"], due_on=TODAY + timedelta(days=1))
    assert messages.queue_due(db, at(db, TODAY)) == 0


def test_a_task_someone_took_themselves_reminds_its_creator_after(db, people):
    task = new(db, people["nora"], due_on=TODAY - timedelta(days=2))
    tasks.take(db, people["tom"], task)
    db.commit()
    messages.queue_due(db, at(db, TODAY))
    assert private(db) == [(messages.OVERDUE_TO_GIVER, people["nora"].id)]


def test_nobody_is_reminded_of_their_own_task_by_way_of_the_creator(db, people):
    task = new(db, people["tom"], due_on=TODAY - timedelta(days=2))
    tasks.take(db, people["tom"], task)
    db.commit()
    assert messages.queue_due(db, at(db, TODAY)) == 0


@pytest.mark.parametrize("change", ["done", "cancelled", "handed_back", "moved"])
def test_finishing_cancelling_or_moving_a_task_stops_its_reminder(db, people, change):
    task = given(db, people)
    messages.queue_due(db, at(db, TODAY))
    if change == "done":
        tasks.mark_done(db, people["tom"], task)
    elif change == "cancelled":
        tasks.cancel(db, people["bea"], task)
    elif change == "handed_back":
        tasks.hand_back(db, people["tom"], task)
    else:
        later = TaskSpec(title=task.title, due_on=TODAY + timedelta(days=5))
        tasks.change(db, people["bea"], task, later)
    db.commit()
    assert facts(db, messages.DUE_TOMORROW) is None


def test_a_moved_task_is_reminded_again_for_its_new_date(db, people):
    task = given(db, people)
    messages.queue_due(db, at(db, TODAY))
    tasks.change(db, people["bea"], task, TaskSpec(title=task.title, due_on=TODAY + timedelta(3)))
    db.commit()
    messages.queue_due(db, at(db, TODAY + timedelta(days=2)))
    assert private(db, messages.DUE_TOMORROW) == [(messages.DUE_TOMORROW, people["tom"].id)] * 2
    assert facts(db, messages.DUE_TOMORROW) is not None


def test_a_deactivated_member_gets_no_reminder(db, people, log_signer):
    given(db, people)
    messages.queue_due(db, at(db, TODAY))
    members.deactivate(db, people["tom"], people["bea"].id, signer=log_signer, channel="web")
    db.commit()
    tz = community.timezone(db)
    assert outbox.pending(db, now=at(db, TODAY, 13), tz=tz) == []
