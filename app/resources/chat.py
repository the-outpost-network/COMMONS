"""The ledger in the chat: what Resources adds to the assistant (app/base/chat_parts.py).

Logging, correcting and listing entries, and the levels in the current state.
Logging is always as the sender; what the model fills in is checked against the
member's own words (`chat_ledger.grounded`, `chat_fix.grounded`).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base.assistant_tools import NUMBER, Tool, one_of, optional, text
from app.base.chat_outcome import Outcome
from app.base.chat_parts import ChatPart, StateLines, Turn
from app.base.chat_text import clipped, is_question
from app.base.models import Member
from app.i18n import en
from app.resources import categories, chat_fix, chat_ledger, chat_levels
from app.resources.chat_fix import FixRequest
from app.resources.chat_ledger import LogRequest
from app.resources.chat_levels import Question

# Words a model can't mix up -> the ledger's types.
ENTRY_TYPES = {"used_up": "use", "added": "add", "how_much_there_is_now": "reading"}


def tools(resources: Sequence[str]) -> list[Tool]:
    if not resources:
        return []
    resource = one_of(resources)
    amount = optional({"type": "number"})
    unit = optional(text(20))
    return [
        Tool(
            "log_entry",
            "Write down that some of a resource was used up, that some was added, or how much "
            "there is now.",
            {
                "resource": resource,
                "entry_type": one_of(ENTRY_TYPES),
                "amount": amount,
                "unit": unit,
                "day": one_of(["today", "yesterday"]),
                "time": optional({"type": "string", "pattern": "^[0-9]{1,2}:[0-9]{2}$"}),
                "note": optional(text(140)),
            },
        ),
        Tool(
            "correct_entry",
            "Correct the amount of something written down earlier, or undo it.",
            {
                "resource": optional(resource),
                "entry_ref": optional(NUMBER),
                "amount": amount,
                "unit": unit,
            },
        ),
        Tool(
            "show_history",
            "Show the list of the last entries written down for a resource.",
            {"resource": resource, "count": {"type": "integer", "minimum": 1, "maximum": 20}},
            changes=False,
        ),
    ]


# "log it for @adelia", "as Nora", "on behalf of Frida": logging is always as the
# sender, so a request naming someone else is refused instead of half-obeyed.
_FOR_SOMEONE_ELSE = re.compile(
    r"\b[Oo]n\s+behalf\s+of\b|\b(?:[Aa]s|[Ff]or)\s+(?:@\w|[A-Z][a-z]+\b(?!\s+(?:tank|wood)))"
)


def logs_for_someone_else(message: str) -> bool:
    return bool(_FOR_SOMEONE_ELSE.search(message))


# "undo Frida's entry": without an entry number, undo only ever reaches the
# sender's own entries, so a request naming someone is answered, not half-obeyed.
_SOMEONES = re.compile(r"\b(?!It\b|That\b|What\b|There\b)[A-Z][a-z]+['\u2019]s\b|@\w")


def names_someone(message: str) -> bool:
    return bool(_SOMEONES.search(message))


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def log_request_from_model(data: dict[str, Any], message: str, said: str = "") -> LogRequest:
    """`said`: `message`, after what the member wrote to the questions before it."""
    day = data.get("day")
    proposal = LogRequest(
        resource=clipped(data.get("resource"), 60),
        entry_type=ENTRY_TYPES.get(str(data.get("entry_type"))),
        amount=_number(data.get("amount")),
        unit=clipped(data.get("unit"), 20),
        day=day if day in ("today", "yesterday") else None,
        time=clipped(data.get("time"), 5),
        note=clipped(data.get("note"), 140),
        about_someone_else=logs_for_someone_else(message),
    )
    return replace(
        chat_ledger.grounded(proposal, said or message), is_question=is_question(message)
    )


def fix_request_from_model(data: dict[str, Any], message: str) -> FixRequest:
    ref = data.get("entry_ref")
    if isinstance(ref, bool) or not isinstance(ref, int):
        ref = None
    proposal = FixRequest(
        entry_ref=ref,
        amount=_number(data.get("amount")),
        resource=clipped(data.get("resource"), 60),
        unit=clipped(data.get("unit"), 20),
        about_someone_else=names_someone(message),
    )
    return chat_fix.grounded(proposal, message)


def question_from_model(data: dict[str, Any]) -> Question:
    count = data.get("count")
    if isinstance(count, bool) or not isinstance(count, int):
        count = chat_levels.HISTORY_DEFAULT
    return Question("history", clipped(data.get("resource"), 60), max(1, min(count, 20)))


class ResourcesChat(ChatPart):
    position = 20

    def tools(self, db: Session, now: datetime) -> list[Tool]:
        return tools([c.name for c in categories.list_active(db)])

    def carry_out(
        self, db: Session, turn: Turn, step: dict[str, Any], offer: Any
    ) -> Outcome | None:
        message = turn.chat.text
        if step["tool"] == "log_entry":
            request = log_request_from_model(step, message, turn.said)
            return chat_ledger.log(db, turn.member, request, now=turn.now, tz=turn.tz)
        if step["tool"] == "correct_entry":
            fix = fix_request_from_model(step, message)
            return chat_fix.fix(db, turn.member, fix, now=turn.now, tz=turn.tz)
        if step["tool"] == "show_history":
            question = question_from_model(step)
            category = chat_ledger.resolve(db, question.resource)
            if category is None or not chat_ledger.named_in(category, turn.said, [category]):
                return None  # a list nobody asked for
            return Outcome(chat_levels.answer(db, question, turn.now, turn.tz), done=True)
        return None

    def without_model(self, db: Session, turn: Turn) -> Outcome | None:
        message = turn.chat.text
        fix = chat_fix.parse_fix_rule(message)
        if fix is not None and chat_fix.rule_applies(db, fix):
            reply = chat_fix.fix(db, turn.member, fix, now=turn.now, tz=turn.tz).reply
            return Outcome(reply, done=True)
        request = chat_ledger.parse_log_rule(message)
        if request is not None and chat_ledger.rule_applies(db, request):
            reply = chat_ledger.log(db, turn.member, request, now=turn.now, tz=turn.tz).reply
            return Outcome(reply, done=True)
        q = chat_levels.parse_question_rule(message)
        if q is not None and (q.resource is None or chat_ledger.resolve(db, q.resource)):
            return Outcome(chat_levels.answer(db, q, turn.now, turn.tz), done=True)
        return None

    def names_in_use(self, db: Session, now: datetime, without: frozenset[str]) -> list[str]:
        lines = []
        for c in categories.list_active(db):
            also = f" ({', '.join(c.alias_names)})" if c.alias_names else ""
            lines.append(f"- {c.name}{also}, in {c.unit}")
        return lines

    def state(self, db: Session, member: Member, now: datetime, tz: ZoneInfo) -> list[StateLines]:
        return [StateLines(40, en.STATE_LEVELS, chat_levels.levels_reply(db, None, now))]


CHAT = ResourcesChat()
