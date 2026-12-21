"""Tasks: who may create, take, give, finish and cancel one, with the same checks
for the web pages and the chat. Callers commit.

| | Any member | Board and admin |
|---|---|---|
| Create a task | yes | yes |
| Take an open task | yes | yes |
| Give it to someone else | no | yes |
| Hand back a task they have | yes | yes |
| Mark it done | their own | any |
| Change or cancel it | if they created it and nobody else has it | any |

The rights are the roles' (app/tasks/permissions.py), never role names. A done task
can be reopened by whoever marked it done, on the same day.

A task that belongs to a resource can bring something to it ("Collect firewood").
Marking it done then logs the amount brought, as an added entry by whoever marks it
done, through Resources' `refills` part. Without an amount, what they added to that
resource earlier the same day is linked instead, so nothing is logged twice; with 0
nothing is linked. A task keeps its entry if it is reopened or the entry is undone.

A task can follow from a vote that ended with a winning answer ("Repaint the
hall?"), never from one without a decision. One vote can lead to several tasks. The
task points at the vote, through Voting's `votes` part; with Voting switched off no
task can be created for a vote, and none shows one.

Two people taking the
same task at the same moment: the row is locked, so one gets it and the other is
told who has it. Each change publishes an event (`task.created`, `task.changed`,
`task.assigned`, `task.handed_back`, `task.done`, `task.reopened`,
`task.cancelled`) once it is committed, and queues the private messages it causes
(app/tasks/messages.py): to everyone it affects, never to the person who made it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import community, features, members
from app.base.events import Event, publish
from app.base.models import User, utcnow
from app.i18n import en
from app.notifications import outbox
from app.tasks.models import DESCRIPTION_MAX, SIZES, TITLE_MAX, Task
from app.tasks.permissions import ASSIGN_TASKS, CREATE_TASKS, MANAGE_TASKS, TAKE_TASKS

# The private messages a change causes; their facts are in app/tasks/messages.py.
YOURS = "task.yours"
HANDED_BACK = "task.handed_back"
FINISHED = "task.finished"
CHANGED = "task.changed"
CANCELLED = "task.cancelled"
TAKEN_AWAY = "task.taken_away"
REOPENED = "task.reopened"


class TaskError(ValueError):
    """A rule was broken; the message can be shown as it is."""


class NotAllowed(TaskError):
    """The person may not do this with this task."""


class Taken(TaskError):
    """Someone else has the task already."""


@dataclass(frozen=True)
class TaskSpec:
    """What a person writes about a task."""

    title: str
    description: str | None = None
    due_on: date | None = None
    size: str | None = None
    resource_id: int | None = None


def get(db: Session, task_id: int) -> Task | None:
    return db.get(Task, task_id)


def today(db: Session, now: datetime | None = None) -> date:
    return (now or utcnow()).astimezone(community.timezone(db)).date()


def _text(value: str | None, limit: int) -> str | None:
    cleaned = " ".join((value or "").split())
    return cleaned[:limit] or None


def check_spec(spec: TaskSpec) -> TaskSpec:
    title = _text(spec.title, TITLE_MAX)
    if not title:
        raise TaskError(en.TASK_NEEDS_TITLE)
    if spec.size is not None and spec.size not in SIZES:
        raise TaskError(en.TASK_BAD_SIZE)
    return TaskSpec(
        title=title,
        description=_text(spec.description, DESCRIPTION_MAX),
        due_on=spec.due_on,
        size=spec.size,
        resource_id=spec.resource_id,
    )


def _event(kind: str, task: Task, actor: User | None, **more) -> Event:
    return Event(
        f"task.{kind}",
        {
            "task_id": task.id,
            "title": task.title,
            "by": actor.id if actor else None,
            "assigned_to": task.assigned_to,
            "due_on": task.due_on.isoformat() if task.due_on else None,
            **more,
        },
    )


def _check_active(actor: User) -> None:
    if not actor.is_active:
        raise NotAllowed(en.TASK_DEACTIVATED)


def _still_going(task: Task) -> None:
    if task.is_cancelled:
        raise TaskError(en.TASK_CANCELLED)
    if task.is_done:
        raise TaskError(en.TASK_ALREADY_DONE)


def _who(db: Session, user_id: int | None) -> str:
    holder = db.get(User, user_id) if user_id else None
    return members.member_name(holder) if holder else en.TASK_SOMEONE


def giver(task: Task) -> int | None:
    """Who to tell about the task: whoever gave it to the person who has it, else
    whoever created it (None when COMMONS did)."""
    if task.assigned_by is not None and task.assigned_by != task.assigned_to:
        return task.assigned_by
    return task.created_by


def _tell(
    db: Session,
    kind: str,
    task: Task,
    to: int | None,
    actor: User,
    now: datetime | None,
    **details,
) -> None:
    """Queue a private message about the task, unless it is for the one who acted."""
    if to is not None and to != actor.id:
        subject = ("task", task.id)
        details = {"by": actor.id, **details}
        outbox.queue(db, kind, user=to, subject=subject, details=details, now=now)


def _as_it_was(task: Task) -> dict:
    """What a task said before a change: its message says what changed."""
    return {
        "title": task.title,
        "due_on": task.due_on.isoformat() if task.due_on else None,
        "size": task.size,
        "description": task.description,
    }


def _locked(db: Session, task: Task) -> Task:
    """The task's row, locked until the commit, as it is now."""
    db.flush()
    found = db.scalars(
        select(Task)
        .where(Task.id == task.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    return found


# --- creating and changing -----------------------------------------------------------


def create(
    db: Session,
    actor: User | None,
    spec: TaskSpec,
    *,
    proposal_id: int | None = None,
    forecast_run_id: int | None = None,
    now: datetime | None = None,
) -> Task:
    """A new open task. `actor` None: COMMONS creates it, from a forecast shortage."""
    if actor is not None:
        _check_active(actor)
        if not actor.may(CREATE_TASKS):
            raise NotAllowed(en.TASK_NOT_CREATOR)
    spec = check_spec(spec)
    if proposal_id is not None and not may_follow(db, proposal_id):
        raise TaskError(en.TASK_VOTE_UNDECIDED)
    task = Task(
        title=spec.title,
        description=spec.description,
        due_on=spec.due_on,
        size=spec.size,
        resource_id=spec.resource_id,
        proposal_id=proposal_id,
        forecast_run_id=forecast_run_id,
        created_by=actor.id if actor else None,
        created_at=now or utcnow(),
    )
    db.add(task)
    db.flush()
    publish(db, _event("created", task, actor))
    return task


def may_change(actor: User, task: Task) -> bool:
    """Board and admins any task; its creator while nobody else has it."""
    if not actor.is_active:
        return False
    if actor.may(MANAGE_TASKS):
        return True
    own = task.created_by == actor.id and actor.may(CREATE_TASKS)
    return own and task.assigned_to in (None, actor.id)


def change(db: Session, actor: User, task: Task, spec: TaskSpec) -> None:
    """Change what a task says, while it is neither done nor cancelled."""
    if not may_change(actor, task):
        raise NotAllowed(en.TASK_NOT_YOURS_TO_CHANGE)
    _still_going(task)
    spec = check_spec(spec)
    before = _as_it_was(task)
    task.title = spec.title
    task.description = spec.description
    task.due_on = spec.due_on
    task.size = spec.size
    task.resource_id = spec.resource_id
    db.flush()
    publish(db, _event("changed", task, actor))
    if _as_it_was(task) != before:
        _tell(db, CHANGED, task, task.assigned_to, actor, None, before=before)


def cancel(db: Session, actor: User, task: Task, *, now: datetime | None = None) -> None:
    """Cancel a task; it stays, so the record of it does too."""
    if not may_change(actor, task):
        raise NotAllowed(en.TASK_NOT_YOURS_TO_CHANGE)
    _still_going(task)
    task.cancelled_at = now or utcnow()
    task.cancelled_by = actor.id
    db.flush()
    publish(db, _event("cancelled", task, actor))
    for told in {task.assigned_to, task.created_by} - {None}:
        _tell(db, CANCELLED, task, told, actor, now)


# --- who has it ----------------------------------------------------------------------


def _give(db: Session, actor: User, task: Task, to: User, now: datetime | None) -> None:
    task = _locked(db, task)
    _still_going(task)
    if task.assigned_to is not None and task.assigned_to != to.id:
        raise Taken(en.TASK_TAKEN.format(who=_who(db, task.assigned_to)))
    if task.assigned_to == to.id:
        return
    task.assigned_to = to.id
    task.assigned_by = actor.id
    task.assigned_at = now or utcnow()
    db.flush()
    publish(db, _event("assigned", task, actor, took=actor.id == to.id))
    _tell(db, YOURS, task, to.id, actor, now)


def take(db: Session, actor: User, task: Task, *, now: datetime | None = None) -> None:
    """The actor takes an open task. Someone else was quicker: they are told who."""
    _check_active(actor)
    if not actor.may(TAKE_TASKS):
        raise NotAllowed(en.TASK_NOT_TAKER)
    _give(db, actor, task, actor, now)


def assign(db: Session, actor: User, task: Task, to: User, *, now: datetime | None = None) -> None:
    """Board and admins give a task to someone, also one that someone else has."""
    _check_active(actor)
    if to.id == actor.id:
        take(db, actor, task, now=now)
        return
    if not actor.may(ASSIGN_TASKS):
        raise NotAllowed(en.TASK_NOT_ASSIGNER)
    if not to.is_active:
        raise TaskError(en.TASK_MEMBER_DEACTIVATED)
    task = _locked(db, task)
    _still_going(task)
    if task.assigned_to is not None and task.assigned_to != to.id:
        before = task.assigned_to
        task.assigned_to = None
        task.assigned_at = None
        task.assigned_by = None
        db.flush()
        publish(db, _event("handed_back", task, actor, had=before))
        _tell(db, TAKEN_AWAY, task, before, actor, now)
    _give(db, actor, task, to, now)


def hand_back(db: Session, actor: User, task: Task) -> None:
    """Whoever has the task gives it back; board and admins can take it from them."""
    _check_active(actor)
    _still_going(task)
    if task.assigned_to is None:
        raise TaskError(en.TASK_NOBODY_HAS_IT)
    if task.assigned_to != actor.id and not actor.may(MANAGE_TASKS):
        raise NotAllowed(en.TASK_NOT_YOURS)
    before, told = task.assigned_to, giver(task)
    task.assigned_to = None
    task.assigned_by = None
    task.assigned_at = None
    db.flush()
    publish(db, _event("handed_back", task, actor, had=before))
    _tell(db, HANDED_BACK, task, told, actor, None, had=before)
    _tell(db, TAKEN_AWAY, task, before, actor, None)


# --- done ----------------------------------------------------------------------------


def _refills(db: Session):
    found = features.parts(db, "refills")
    return found[0] if found else None


def refill_unit(db: Session, task: Task) -> str | None:
    """The unit of what the task can bring, if marking it done can log an amount."""
    refills = _refills(db)
    if refills is None or task.resource_id is None or task.entry_id is not None:
        return None
    return refills.unit(db, task.resource_id)


def earlier_refill(db: Session, member: User, task: Task, now: datetime) -> int | None:
    """What `member` added to the task's resource earlier today and no task has yet."""
    if refill_unit(db, task) is None:
        return None
    tz = community.timezone(db)
    since = datetime.combine(today(db, now), time(), tz)
    linked = set(db.scalars(select(Task.entry_id).where(Task.entry_id.is_not(None))))
    found = _refills(db).logged_since(db, member, task.resource_id, since)
    return next((e for e in found if e not in linked), None)


def _votes(db: Session):
    found = features.parts(db, "votes")
    return found[0] if found else None


def vote_question(db: Session, proposal_id: int | None) -> str | None:
    """The question of the vote a task follows from, while Voting is on."""
    votes = _votes(db)
    if votes is None or proposal_id is None:
        return None
    return votes.question(db, proposal_id)


def may_follow(db: Session, proposal_id: int) -> bool:
    """A task can be created for this vote: it ended with a winning answer."""
    votes = _votes(db)
    return votes is not None and votes.has_decision(db, proposal_id)


def for_vote(db: Session, proposal_id: int) -> list[Task]:
    """The tasks that follow from a vote, cancelled ones left out, oldest first."""
    return list(
        db.scalars(
            select(Task)
            .where(Task.proposal_id == proposal_id, Task.cancelled_at.is_(None))
            .order_by(Task.id)
        )
    )


def resource_name(db: Session, task: Task) -> str | None:
    """The name of the resource the task belongs to, while Resources is on."""
    if task.resource_id is None:
        return None
    for part in features.parts(db, "resource_names"):
        for rid, name, _active in part(db):
            if rid == task.resource_id:
                return name
    return None


def entry_text(db: Session, task: Task) -> str | None:
    """The entry the task logged, as it counts now; None without one or Resources."""
    refills = _refills(db)
    if refills is None or task.entry_id is None:
        return None
    return refills.describe(db, task.entry_id)


def mark_done(
    db: Session,
    actor: User,
    task: Task,
    *,
    brought: float | None = None,
    channel: str = "web",
    now: datetime | None = None,
) -> None:
    """Whoever has the task marks it done; board and admins any task.

    `brought`: the amount a task that belongs to a resource brought, logged as an
    added entry. None links what the member added earlier today, if anything; 0 says
    it brought nothing.
    """
    _check_active(actor)
    _still_going(task)
    if task.assigned_to != actor.id and not actor.may(MANAGE_TASKS):
        raise NotAllowed(en.TASK_NOT_YOURS)
    now = now or utcnow()
    if refill_unit(db, task) is not None:
        if brought:
            try:
                task.entry_id = _refills(db).log(
                    db, actor, task.resource_id, brought, channel=channel, now=now
                )
            except ValueError as e:
                raise TaskError(str(e)) from e
        elif brought is None:
            task.entry_id = earlier_refill(db, actor, task, now)
    task.done_at = now
    task.done_by = actor.id
    db.flush()
    publish(db, _event("done", task, actor, entry_id=task.entry_id))
    for told in {giver(task), task.assigned_to} - {None}:
        _tell(db, FINISHED, task, told, actor, now)


def reopen(db: Session, actor: User, task: Task, *, now: datetime | None = None) -> None:
    """Undo "done", by whoever marked it done, on the same day."""
    _check_active(actor)
    if not task.is_done:
        raise NotAllowed(en.TASK_NOT_DONE)
    if task.done_by != actor.id:
        raise NotAllowed(en.TASK_ONLY_WHO_MARKED_IT)
    if today(db, task.done_at) != today(db, now):
        raise TaskError(en.TASK_REOPEN_SAME_DAY)
    task.done_at = None
    task.done_by = None
    db.flush()
    publish(db, _event("reopened", task, actor))
    _tell(db, REOPENED, task, task.assigned_to, actor, now)


# --- reading -------------------------------------------------------------------------


def open_and_assigned(db: Session) -> list[Task]:
    """Tasks that aren't done or cancelled, the ones due first first."""
    return list(
        db.scalars(
            select(Task)
            .where(Task.done_at.is_(None), Task.cancelled_at.is_(None))
            .order_by(Task.due_on.is_(None), Task.due_on, Task.id)
        )
    )


def done_since(db: Session, since: datetime) -> list[Task]:
    """The tasks done since `since`, latest first."""
    return list(
        db.scalars(
            select(Task)
            .where(Task.done_at.is_not(None), Task.done_at >= since)
            .order_by(Task.done_at.desc())
        )
    )


def export(db: Session, member: User) -> dict[str, list[dict]]:
    """The tasks the member created, has or finished, for their data download."""
    rows = db.scalars(
        select(Task)
        .where(
            (Task.created_by == member.id)
            | (Task.assigned_to == member.id)
            | (Task.done_by == member.id)
        )
        .order_by(Task.id)
    )
    return {
        "tasks": [
            {
                "id": t.id,
                "title": t.title,
                "description": t.description,
                "due_on": t.due_on.isoformat() if t.due_on else None,
                "size": t.size,
                "created_by_me": t.created_by == member.id,
                "mine": t.assigned_to == member.id,
                "done_at": t.done_at.isoformat() if t.done_at else None,
                "done_by_me": t.done_by == member.id,
                "entry_id": t.entry_id,
                "vote_id": t.proposal_id,
                "cancelled_at": t.cancelled_at.isoformat() if t.cancelled_at else None,
                "created_at": t.created_at.isoformat(),
            }
            for t in rows
        ]
    }
