"""Tasks on the web: /tasks*. For every signed-in member.

The list has three parts: the member's own tasks, the others that aren't done, and
those done lately, with who did them. "I'll do it" and "Done" are one tap from the
list. A form creates a task, and a page for one task changes, hands back, gives,
cancels or reopens it, as far as the member may. Everything goes through
`app.tasks.tasks` as the signed-in member, with the same checks as the chat. Every
POST needs the CSRF token and redirects afterwards.

The resources a task can belong to come from Resources (its `resource_names`
part), and the vote a task follows from from Voting (its `votes` part), so tasks
work with either switched off. A vote that ended with a winning answer lists its
tasks and offers "Add a task" (Tasks' `vote_sections` part), which opens the form
for a task that follows from it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from app.base import features, members
from app.base.auth import DB, CsrfChecked, CurrentSession, SignedIn
from app.base.features import PageSection
from app.base.models import User, utcnow
from app.i18n import en
from app.tasks import tasks
from app.tasks.models import SIZES, Task
from app.tasks.permissions import ASSIGN_TASKS, CREATE_TASKS, MANAGE_TASKS, TAKE_TASKS
from app.tasks.tasks import TaskError, TaskSpec

router = APIRouter(prefix="/tasks")
HOME = "/tasks"
DONE_LATELY_DAYS = 14


@dataclass(frozen=True)
class Line:
    """One task as a line of the list."""

    task: Task
    who: str | None  # who has it, or who did it
    resource: str | None
    overdue: bool
    can_take: bool
    can_finish: bool
    brings: str | None  # the unit of what finishing it can log
    entry: str | None  # what it logged when it was done
    vote: str | None  # the question of the vote it follows from


def resource_names(db: Session) -> dict[int, tuple[str, bool]]:
    """Every resource by id: its name, and whether it is still in use."""
    return {
        rid: (name, active)
        for part in features.parts(db, "resource_names")
        for rid, name, active in part(db)
    }


def _line(db: Session, task: Task, member: User, names: dict, today: date) -> Line:
    holder = task.done_by if task.is_done else task.assigned_to
    who = members.member_name(db.get(User, holder)) if holder else None
    can_finish = task.is_assigned and (task.assigned_to == member.id or member.may(MANAGE_TASKS))
    return Line(
        task=task,
        who=who,
        resource=names.get(task.resource_id, (None,))[0] if task.resource_id else None,
        overdue=bool(task.due_on and task.due_on < today and not task.is_done),
        can_take=task.is_open and member.may(TAKE_TASKS),
        can_finish=can_finish,
        brings=tasks.refill_unit(db, task) if can_finish else None,
        entry=tasks.entry_text(db, task),
        vote=tasks.vote_question(db, task.proposal_id),
    )


def _render(request: Request, current: CurrentSession, template: str, status=200, **context):
    return request.app.state.templates.TemplateResponse(
        request,
        template,
        {"current": current, "nav": "tasks", "sizes": en.TASK_SIZES, **context},
        status_code=status,
    )


def _list(request: Request, db: Session, current: CurrentSession, *, problem=None, status=200):
    member = current.member
    names = resource_names(db)
    today = tasks.today(db)
    going = tasks.open_and_assigned(db)
    since = utcnow() - timedelta(days=DONE_LATELY_DAYS)

    def line(t: Task) -> Line:
        return _line(db, t, member, names, today)

    return _render(
        request,
        current,
        "tasks.html",
        status,
        mine=[line(t) for t in going if t.assigned_to == member.id],
        others=[line(t) for t in going if t.assigned_to != member.id],
        done=[line(t) for t in tasks.done_since(db, since)],
        problem=problem,
    )


@router.get("")
def task_list(request: Request, db: DB, current: SignedIn) -> Response:
    return _list(request, db, current)


def _task(db: Session, task_id: int) -> Task:
    task = tasks.get(db, task_id)
    if task is None:
        raise HTTPException(status_code=404)
    return task


def _tapped(request, db, current, task_id: int, act) -> Response:
    """A one-tap action from the list: back to the list, or the list with why not."""
    task = _task(db, task_id)
    try:
        act(db, current.member, task)
    except tasks.NotAllowed as e:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(e)) from e
    except TaskError as e:
        db.rollback()
        return _list(request, db, current, problem=str(e), status=409)
    db.commit()
    return RedirectResponse(f"{HOME}#task-{task_id}", status_code=303)


@router.post("/{task_id}/take")
def take(request: Request, db: DB, current: CsrfChecked, task_id: int) -> Response:
    return _tapped(request, db, current, task_id, tasks.take)


def _amount(raw: str) -> float | None:
    """What was brought, from the Done form; None when it is empty."""
    text = raw.strip().replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        raise TaskError(en.TASK_BAD_AMOUNT) from None


@router.post("/{task_id}/done")
async def done(request: Request, db: DB, current: CsrfChecked, task_id: int) -> Response:
    raw = str((await request.form()).get("brought", ""))

    def finish(db: Session, member: User, task: Task) -> None:
        tasks.mark_done(db, member, task, brought=_amount(raw))

    return _tapped(request, db, current, task_id, finish)


# --- creating and changing -------------------------------------------------------------


def _people(db: Session) -> list[User]:
    return [m for m in members.list_members(db) if m.is_active]


def _form_context(db: Session, current: CurrentSession, task: Task | None, form, errors):
    vote_id = int(form["vote"]) if form.get("vote", "").isdigit() else None
    names = resource_names(db)
    shown = {rid: name for rid, (name, active) in names.items() if active}
    if task is not None and task.resource_id in names:
        shown[task.resource_id] = names[task.resource_id][0]
    return {
        "task": task,
        "form": form,
        "errors": errors,
        "resources": shown,
        "people": _people(db) if current.member.may(ASSIGN_TASKS) else None,
        "who": members.member_name,
        "vote": tasks.vote_question(db, vote_id) if task is None else None,
    }


def _form_of(task: Task | None) -> dict[str, str]:
    if task is None:
        return {
            "title": "", "description": "", "due_on": "", "size": "", "resource": "", "to": "",
            "vote": "",
        }  # fmt: skip
    return {
        "title": task.title,
        "description": task.description or "",
        "due_on": task.due_on.isoformat() if task.due_on else "",
        "size": task.size or "",
        "resource": str(task.resource_id or ""),
        "to": str(task.assigned_to or ""),
    }


async def _read(request: Request) -> dict[str, str]:
    raw = await request.form()
    keys = ("title", "description", "due_on", "size", "resource", "to", "vote")
    return {k: str(raw.get(k, "")).strip() for k in keys}


def _spec(db: Session, form: dict[str, str]) -> tuple[TaskSpec | None, dict[str, str]]:
    errors: dict[str, str] = {}
    due_on = None
    if form["due_on"]:
        try:
            due_on = date.fromisoformat(form["due_on"])
        except ValueError:
            errors["due_on"] = en.TASK_BAD_DAY
    size = form["size"] or None
    if size is not None and size not in SIZES:
        errors["size"] = en.TASK_BAD_SIZE
    resource_id = None
    if form["resource"]:
        names = resource_names(db)
        if not form["resource"].isdigit() or int(form["resource"]) not in names:
            errors["resource"] = en.TASK_BAD_RESOURCE
        else:
            resource_id = int(form["resource"])
    if not form["title"]:
        errors["title"] = en.TASK_NEEDS_TITLE
    if errors:
        return None, errors
    spec = TaskSpec(
        title=form["title"],
        description=form["description"] or None,
        due_on=due_on,
        size=size,
        resource_id=resource_id,
    )
    return spec, {}


def _person(db: Session, current: CurrentSession, raw: str) -> User | None:
    if not raw:
        return None
    if not current.member.may(ASSIGN_TASKS) and raw != str(current.member.id):
        raise HTTPException(status_code=403, detail=en.TASK_NOT_ASSIGNER)
    person = members.get(db, int(raw)) if raw.isdigit() else None
    if person is None:
        raise HTTPException(status_code=404)
    return person


@router.get("/new")
def new_form(
    request: Request, db: DB, current: SignedIn, vote: Annotated[int | None, Query()] = None
) -> Response:
    form = _form_of(None)
    if vote is not None:
        if not tasks.may_follow(db, vote):
            raise HTTPException(status_code=404)
        form["vote"] = str(vote)
    return _render(request, current, "task_form.html", **_form_context(db, current, None, form, {}))


@router.post("")
async def create(request: Request, db: DB, current: CsrfChecked) -> Response:
    form = await _read(request)
    spec, errors = _spec(db, form)
    person = _person(db, current, form["to"])
    vote_id = int(form["vote"]) if form["vote"].isdigit() else None
    if vote_id is not None and not tasks.may_follow(db, vote_id):
        spec, errors = None, {**errors, "vote": en.TASK_VOTE_UNDECIDED}
    if spec is not None:
        try:
            task = tasks.create(db, current.member, spec, proposal_id=vote_id)
            if person is not None:
                tasks.assign(db, current.member, task, person)
        except tasks.NotAllowed as e:
            db.rollback()
            raise HTTPException(status_code=403, detail=str(e)) from e
        except TaskError as e:
            db.rollback()
            errors = {"title": str(e)}
        else:
            db.commit()
            return RedirectResponse(f"{HOME}#task-{task.id}", status_code=303)
    context = _form_context(db, current, None, form, errors)
    return _render(request, current, "task_form.html", 400, **context)


def _one(request, db, current, task: Task, *, form=None, errors=None, problem=None, status=200):
    member = current.member
    names = resource_names(db)
    line = _line(db, task, member, names, tasks.today(db))
    creator = db.get(User, task.created_by) if task.created_by else None
    context = _form_context(db, current, task, form or _form_of(task), errors or {})
    return _render(
        request,
        current,
        "task.html",
        status,
        line=line,
        creator=members.member_name(creator) if creator else en.TASK_FROM_COMMONS,
        may_change=tasks.may_change(member, task) and not (task.is_done or task.is_cancelled),
        may_hand_back=task.is_assigned
        and (task.assigned_to == member.id or member.may(MANAGE_TASKS)),
        may_reopen=task.is_done and task.done_by == member.id,
        problem=problem,
        **context,
    )


@router.get("/{task_id}")
def one_task(request: Request, db: DB, current: SignedIn, task_id: int) -> Response:
    return _one(request, db, current, _task(db, task_id))


@router.post("/{task_id}")
async def change(request: Request, db: DB, current: CsrfChecked, task_id: int) -> Response:
    task = _task(db, task_id)
    form = await _read(request)
    spec, errors = _spec(db, form)
    if spec is not None:
        try:
            tasks.change(db, current.member, task, spec)
            person = _person(db, current, form["to"]) if form["to"] else None
            if person is not None and person.id != task.assigned_to:
                tasks.assign(db, current.member, task, person)
        except tasks.NotAllowed as e:
            db.rollback()
            raise HTTPException(status_code=403, detail=str(e)) from e
        except TaskError as e:
            db.rollback()
            return _one(
                request, db, current, _task(db, task_id), form=form, problem=str(e), status=409
            )
        db.commit()
        return RedirectResponse(f"{HOME}/{task_id}", status_code=303)
    return _one(request, db, current, task, form=form, errors=errors, status=400)


def _acted(request, db, current, task_id: int, act) -> Response:
    task = _task(db, task_id)
    try:
        act(db, current.member, task)
    except tasks.NotAllowed as e:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(e)) from e
    except TaskError as e:
        db.rollback()
        return _one(request, db, current, _task(db, task_id), problem=str(e), status=409)
    db.commit()
    return RedirectResponse(f"{HOME}/{task_id}", status_code=303)


@router.post("/{task_id}/hand-back")
def hand_back(request: Request, db: DB, current: CsrfChecked, task_id: int) -> Response:
    return _acted(request, db, current, task_id, tasks.hand_back)


@router.post("/{task_id}/cancel")
def cancel(request: Request, db: DB, current: CsrfChecked, task_id: int) -> Response:
    return _acted(request, db, current, task_id, tasks.cancel)


@router.post("/{task_id}/reopen")
def reopen(request: Request, db: DB, current: CsrfChecked, task_id: int) -> Response:
    return _acted(request, db, current, task_id, tasks.reopen)


# --- the board ---------------------------------------------------------------------------


def board_section(db: Session, member: User) -> PageSection:
    """How many tasks are open, and the next one that is due."""
    going = tasks.open_and_assigned(db)
    due = [t for t in going if t.due_on is not None]
    names = resource_names(db)
    today = tasks.today(db)
    return PageSection(
        "board_tasks.html",
        {
            "open": sum(1 for t in going if t.is_open),
            "going": len(going),
            "next": _line(db, due[0], member, names, today) if due else None,
        },
    )


# --- on the page of a vote -------------------------------------------------------------


def vote_section(db: Session, member: User, proposal_id: int) -> PageSection | None:
    """The tasks that follow from a vote, and "Add a task" once it has a winning answer."""
    may_add = member.may(CREATE_TASKS) and tasks.may_follow(db, proposal_id)
    found = tasks.for_vote(db, proposal_id)
    if not found and not may_add:
        return None
    names = resource_names(db)
    today = tasks.today(db)
    return PageSection(
        "vote_tasks.html",
        {
            "lines": [_line(db, t, member, names, today) for t in found],
            "add": f"/tasks/new?vote={proposal_id}" if may_add else None,
        },
    )
