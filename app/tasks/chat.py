"""Tasks in the private chat: "what do I have to do?", "I'll collect the firewood",
"someone should fix the gate by Friday".

With a message that names a task, the model sees that task and who does it. A tool
lists the member's own tasks and the open ones nobody has yet, those due first, and
there is a tool for each step: create, take, assign, hand back, finish. Each
acts as the member through `app.tasks.tasks`, the same functions and rights checks
as the web. Creating and assigning tell others, so they are two steps
(app/base/drafts.py): the tool writes down what COMMONS understood and says it, and
`confirm_task` does it, but only from a later message, once the member has seen it.
Taking and finishing one's own happen at once.

A task is named in the member's words. When more than one could be meant, nothing
happens and the answer lists them, so COMMONS asks which.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from langchain_core.tools import BaseTool
from sqlalchemy.orm import Session

from app.base import days, drafts, members
from app.base.assistant_tools import tool
from app.base.chat_parts import ChatPart, Turn
from app.base.models import User
from app.i18n import en
from app.tasks import tasks
from app.tasks.models import SIZES, Task
from app.tasks.permissions import ASSIGN_TASKS, CREATE_TASKS, MANAGE_TASKS, TAKE_TASKS
from app.tasks.tasks import TaskError, TaskSpec

DRAFT = "task"
SHOWN = 5  # tasks of each kind the model sees; the prompt has to stay short
CREATE, ASSIGN = "create", "assign"
LATELY = timedelta(days=14)  # done tasks look_up still knows


def _day(d: date) -> str:
    return f"{d:%A} {d.day} {d:%B}"


def describe(task: Task) -> str:
    """One task in a line: its number, title, due day and size."""
    text = f"#{task.id} {task.title}"
    if task.due_on:
        text += " " + en.TASK_CHAT_DUE.format(day=_day(task.due_on))
    if task.size:
        text += f" ({en.TASK_SIZES[task.size]})"
    return text


def _due_first(found: list[Task]) -> list[Task]:
    return sorted(found, key=lambda t: (t.due_on is None, t.due_on or date.min, t.id))


def _listed(found: list[Task]) -> str:
    shown = "; ".join(describe(t) for t in found[:SHOWN])
    if len(found) > SHOWN:
        shown += "; " + en.TASK_CHAT_AND_MORE.format(n=len(found) - SHOWN)
    return shown


def seen(db: Session, member: User) -> list[str]:
    """The member's own tasks and the open ones nobody has yet, due first."""
    going = tasks.open_and_assigned(db)
    mine = _due_first([t for t in going if t.assigned_to == member.id])
    free = _due_first([t for t in going if t.is_open])
    return [
        en.TASK_CHAT_YOURS.format(tasks=_listed(mine)) if mine else en.TASK_CHAT_YOURS_NONE,
        en.TASK_CHAT_OPEN.format(tasks=_listed(free)) if free else en.TASK_CHAT_OPEN_NONE,
    ]


def _words(text: str) -> set[str]:
    return {
        w for w in re.findall(r"\w+", text.casefold()) if len(w) > 3
    }  # longer than "the", "and", "fix"


def pick(candidates: list[Task], words: str) -> Task | str:
    """The task the member means, or what to say instead: none fits, or which one?"""
    words = words.strip()
    if numbered := re.match(r"#?(\d+)\b", words):
        found = [t for t in candidates if t.id == int(numbered.group(1))]
    else:
        found = [t for t in candidates if t.title.casefold() == words.casefold()]
        if not found:
            said = _words(words)
            scored = [(len(said & _words(t.title)), t) for t in candidates]
            best = max((n for n, _ in scored), default=0)
            found = [t for n, t in scored if best and n == best]
    if len(found) == 1:
        return found[0]
    if not found:
        if not candidates:
            return en.TASK_CHAT_NONE_TO_PICK
        return en.TASK_CHAT_NO_SUCH.format(tasks=_listed(_due_first(candidates)))
    return en.TASK_CHAT_WHICH.format(tasks=_listed(_due_first(found)))


def person(db: Session, words: str) -> User | str:
    """The active member the words name, or what to say instead."""
    said = words.strip().casefold()
    people = [m for m in members.list_members(db) if m.is_active]
    found = [m for m in people if members.member_name(m).casefold() == said]
    if not found:
        found = [
            m for m in people if members.member_name(m).casefold().split()[:1] == said.split()[:1]
        ]
    if len(found) == 1:
        return found[0]
    if not found:
        return en.TASK_CHAT_NO_PERSON.format(name=words.strip())
    return en.TASK_CHAT_WHICH_PERSON.format(names=", ".join(members.member_name(m) for m in found))


def _due(raw: str, today: date) -> date | str | None:
    raw = raw.strip()
    if not raw:
        return None
    try:
        day = days.read_day(raw, today)
    except ValueError as e:
        return str(e)
    if day < today:
        return en.TASK_CHAT_PAST_DAY
    return day


def _ran(db: Session, step) -> str | None:
    """Run one step; the refusal in code's words, or None when it was done."""
    try:
        step()
    except TaskError as e:
        db.rollback()
        return str(e)
    db.commit()
    return None


def draft_create(
    db: Session, member: User, turn: Turn, *, title: str, due: str, size: str, for_whom: str,
    description: str, vote: int = 0,
) -> str:  # fmt: skip
    if not member.may(CREATE_TASKS):
        return en.TASK_NOT_CREATOR
    if vote and not tasks.may_follow(db, vote):
        return en.TASK_VOTE_UNDECIDED
    title = " ".join(title.split())
    if not title:
        return en.TASK_NEEDS_TITLE
    day = _due(due, tasks.today(db, turn.now))
    if isinstance(day, str):
        return day
    to = None
    if for_whom.strip():
        found = person(db, for_whom)
        if isinstance(found, str):
            return found
        if found.id != member.id and not member.may(ASSIGN_TASKS):
            return en.TASK_NOT_ASSIGNER
        to = found
    try:
        spec = tasks.check_spec(
            TaskSpec(title=title, description=description.strip() or None, due_on=day,
                     size=size if size in SIZES else None)
        )  # fmt: skip
    except TaskError as e:
        return str(e)
    details = {
        "do": CREATE,
        "title": spec.title,
        "description": spec.description,
        "due_on": day.isoformat() if day else None,
        "size": spec.size,
        "to": to.id if to else None,
        "vote": vote or None,
    }
    waiting = drafts.waiting(db, member, DRAFT, turn.now)
    if waiting is not None and waiting.details == details:
        return en.TASK_CHAT_ALREADY_WAITING.format(what=describe_draft(db, details, to))
    drafts.save(db, member, DRAFT, details, turn.now)
    db.commit()
    said = describe_draft(db, details, to)
    return en.TASK_CHAT_DRAFT.format(what=said)


def describe_draft(db: Session, details: dict, to: User | None) -> str:
    text = f"“{details['title']}”"
    if details.get("due_on"):
        text += " " + en.TASK_CHAT_DUE.format(day=_day(date.fromisoformat(details["due_on"])))
    if details.get("size"):
        text += f" ({en.TASK_SIZES[details['size']]})"
    if to is not None:
        text += ", " + en.TASK_CHAT_FOR.format(who=members.member_name(to))
    if details.get("vote"):
        question = tasks.vote_question(db, details["vote"])
        text += ", " + en.TASK_CHAT_FOLLOWS_VOTE.format(id=details["vote"], question=question)
    return text


def _what_waits(db: Session, details: dict, to: User | None) -> str:
    """The draft in words: a task to create, or one to give to someone. Empty if either
    is gone, which `confirm` then says."""
    if details["do"] == CREATE:
        return describe_draft(db, details, to)
    task = tasks.get(db, details["task"])
    if task is None or to is None:
        return ""
    return f"{describe(task)}, {en.TASK_CHAT_FOR.format(who=members.member_name(to))}"


def draft_assign(db: Session, member: User, turn: Turn, *, task: str, to: str) -> str:
    if not member.may(ASSIGN_TASKS):
        return en.TASK_NOT_ASSIGNER
    found = pick(tasks.open_and_assigned(db), task)
    if isinstance(found, str):
        return found
    who = person(db, to)
    if isinstance(who, str):
        return who
    details = {"do": ASSIGN, "task": found.id, "to": who.id}
    drafts.save(db, member, DRAFT, details, turn.now)
    db.commit()
    return en.TASK_CHAT_ASSIGN_DRAFT.format(task=describe(found), who=members.member_name(who))


def confirm(db: Session, member: User, turn: Turn) -> str:
    """Do what the member agreed to: the draft from an earlier message."""
    waiting = drafts.waiting(db, member, DRAFT, turn.now)
    if waiting is None:
        return en.TASK_CHAT_NO_DRAFT
    if not drafts.from_earlier_message(waiting, turn.now):
        return en.TASK_CHAT_NOT_SEEN
    d = dict(waiting.details)
    to = members.get(db, d["to"]) if d.get("to") else None
    what = _what_waits(db, d, to)
    if what and drafts.may_mean_something_else(db, turn, waiting, what):
        db.commit()
        return en.TASK_CHAT_MEANT.format(what=what)
    drafts.used(db, waiting)
    try:
        if d["do"] == CREATE:
            spec = TaskSpec(
                title=d["title"],
                description=d.get("description"),
                due_on=date.fromisoformat(d["due_on"]) if d.get("due_on") else None,
                size=d.get("size"),
            )
            task = tasks.create(db, member, spec, proposal_id=d.get("vote"), now=turn.now)
            if to is not None and to.id == member.id:
                tasks.take(db, member, task, now=turn.now)
            elif to is not None:
                tasks.assign(db, member, task, to, now=turn.now)
            said = en.TASK_CHAT_CREATED.format(task=describe(task))
        else:
            task = tasks.get(db, d["task"])
            if task is None or to is None:
                raise TaskError(en.TASK_CHAT_GONE)
            tasks.assign(db, member, task, to, now=turn.now)
            said = en.TASK_CHAT_ASSIGNED.format(task=describe(task), who=members.member_name(to))
    except TaskError as e:
        db.rollback()
        left = drafts.waiting(db, member, DRAFT, turn.now)
        if left is not None:
            drafts.used(db, left)
        db.commit()
        return str(e)
    db.commit()
    return said


def about(db: Session, task: Task) -> str:
    """A task and who does it, did it, or that nobody has it yet, and the vote it
    follows from."""
    said = _who(db, task)
    question = tasks.vote_question(db, task.proposal_id)
    if question:
        said += " " + en.TASK_CHAT_FROM_VOTE.format(id=task.proposal_id, question=question)
    return said


def _who(db: Session, task: Task) -> str:
    if task.is_done:
        who = members.member_name(members.get(db, task.done_by))
        done = en.TASK_CHAT_DONE_BY.format(task=describe(task), who=who, day=_day(task.done_at))
        entry = tasks.entry_text(db, task)
        return f"{done} {en.TASK_CHAT_BROUGHT.format(entry=entry)}" if entry else done
    if task.is_assigned:
        who = members.member_name(members.get(db, task.assigned_to))
        return en.TASK_CHAT_HAS_IT.format(task=describe(task), who=who)
    return en.TASK_CHAT_NOBODY_HAS_IT.format(task=describe(task))


def named(db: Session, words: str, now: datetime) -> list[str]:
    """Tasks going on or done lately whose title shares a word with `words`."""
    said = _words(words)
    if not said:
        return []
    return [
        about(db, t)
        for t in tasks.open_and_assigned(db) + tasks.done_since(db, now - LATELY)
        if said & _words(t.title)
    ]


def for_resource(db: Session, member: User, resource_id: int) -> list[str]:
    """The member's own tasks for a resource they just added to: Tasks' part for the
    Resources chat, so the model can ask whether that finished one."""
    return [
        en.TASK_CHAT_FOR_THIS_RESOURCE.format(task=describe(t), resource=tasks.resource_name(db, t))
        for t in tasks.open_and_assigned(db)
        if t.assigned_to == member.id and t.resource_id == resource_id
    ]


class TasksChat(ChatPart):
    # Tasks are personal: only in the member's private chat with COMMONS.
    position = 40

    def sees(self, db: Session, turn: Turn, message: str) -> list[str]:
        """The tasks the message names, and who does them, in a private chat."""
        if turn.member is None or not turn.direct:
            return []
        return named(db, message, turn.now)

    def look_up(self, db: Session, turn: Turn, words: str) -> list[str]:
        """Tasks whose title has the words, and who does them: every member sees that
        on the Tasks page too."""
        return named(db, words, turn.now)

    def tools(self, db: Session, turn: Turn) -> list[BaseTool]:
        member = turn.member
        if member is None or not turn.direct:
            return []
        now = turn.now

        def mine() -> list[Task]:
            going = tasks.open_and_assigned(db)
            if member.may(MANAGE_TASKS):
                return [t for t in going if t.is_assigned]
            return [t for t in going if t.assigned_to == member.id]

        def tasks_to_do() -> str:
            """The member's own tasks, and the open ones they could help with, due first."""
            return "\n".join(seen(db, member))

        def take_task(task: str) -> str:
            """Give an open task to the member who is writing, at once.

            Args:
                task: The task's number (#12) or the member's words for it.
            """
            found = pick([t for t in tasks.open_and_assigned(db) if t.is_open], task)
            if isinstance(found, str):
                return found
            refused = _ran(db, lambda: tasks.take(db, member, found, now=now))
            return refused or en.TASK_CHAT_TAKEN.format(task=describe(found))

        def finish_task(task: str, brought: float | None = None) -> str:
            """Mark a task the member has as done, at once. A task for a resource also
logs what it brought.

            Args:
                task: The task's number (#12) or the member's words for it.
                brought: How much the member brought, if they said; 0 if it brought \
nothing. Empty if they didn't say.
            """
            found = pick(mine(), task)
            if isinstance(found, str):
                return found
            unit = tasks.refill_unit(db, found)
            if unit and brought is None and tasks.earlier_refill(db, member, found, now) is None:
                resource = tasks.resource_name(db, found)
                return en.TASK_CHAT_NEEDS_BROUGHT.format(
                    task=describe(found), resource=resource, unit=unit
                )
            refused = _ran(
                db,
                lambda: tasks.mark_done(
                    db, member, found, brought=brought, channel="matrix", now=now
                ),
            )
            if refused:
                return refused
            entry = tasks.entry_text(db, found)
            if entry:
                return en.TASK_CHAT_FINISHED_WITH.format(task=describe(found), entry=entry)
            return en.TASK_CHAT_FINISHED.format(task=describe(found))

        def hand_back_task(task: str) -> str:
            """Give back a task the member has, so it is open for others again.

            Args:
                task: The task's number (#12) or the member's words for it.
            """
            found = pick(mine(), task)
            if isinstance(found, str):
                return found
            refused = _ran(db, lambda: tasks.hand_back(db, member, found))
            return refused or en.TASK_CHAT_HANDED_BACK.format(task=describe(found))

        def move_task(task: str, due: str) -> str:
            """Move a task's due date, at once. Only whoever created it, or the board.

            Args:
                task: The task's number (#12) or the member's words for it.
                due: The new day it must be done by, as the member said it, e.g. "friday", \
"monday next week". A date as YYYY-MM-DD.
            """
            found = pick(tasks.open_and_assigned(db), task)
            if isinstance(found, str):
                return found
            day = _due(due, tasks.today(db, now))
            if isinstance(day, str) or day is None:
                return day or en.TASK_BAD_DAY
            spec = TaskSpec(found.title, found.description, day, found.size, found.resource_id)
            refused = _ran(db, lambda: tasks.change(db, member, found, spec))
            return refused or en.TASK_CHAT_MOVED.format(task=describe(found))

        def create_task(
            title: str, due: str = "", size: str = "", for_whom: str = "", description: str = "",
            vote: int = 0,
        ) -> str:  # fmt: skip
            """Write down a new task; confirm_task creates it once the member says yes.

            Args:
                title: What to do, in a few words.
                due: The day it must be done by, as the member said it, e.g. "friday", \
"monday next week". A date as YYYY-MM-DD. Empty if the member gave none.
                size: How long it takes, if the member said.
                for_whom: Who does it, if the member named someone. Empty for anyone.
                description: More about it, in the member's words. Usually empty.
                vote: The number of the ended vote this task follows from. 0 if none.
            """
            return draft_create(
                db, member, turn, title=title, due=due, size=size, for_whom=for_whom,
                description=description, vote=vote,
            )  # fmt: skip

        def assign_task(task: str, to: str) -> str:
            """Write down giving a task to a member; confirm_task does it after a yes.

            Args:
                task: The task's number (#12) or the member's words for it.
                to: The name of the member who should do it.
            """
            return draft_assign(db, member, turn, task=task, to=to)

        def confirm_task() -> str:
            """Create or assign the task the member was shown and said yes to."""
            return confirm(db, member, turn)

        found: list[BaseTool] = [tool(tasks_to_do)]
        if member.may(TAKE_TASKS):
            found.append(tool(take_task))
        found += [tool(finish_task), tool(hand_back_task), tool(move_task)]
        if member.may(CREATE_TASKS):
            found.append(tool(create_task, choices={"size": ("", *SIZES)}))
        if member.may(ASSIGN_TASKS):
            found.append(tool(assign_task))
        if member.may(CREATE_TASKS) or member.may(ASSIGN_TASKS):
            found.append(tool(confirm_task))
        return found


CHAT = TasksChat()
