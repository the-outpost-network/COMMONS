"""The ledger in the chat: what Resources adds to the assistant (app/base/chat_parts.py).

Writing down what was used, added or is there now, correcting or undoing an entry, and
reading levels and recent entries. Writing is always as the member who is writing, with
the ledger's own checks; every number in a reply is written by code from the ledger.
"""

from __future__ import annotations

from typing import Literal

from langchain_core.tools import BaseTool
from sqlalchemy.orm import Session

from app.base.assistant_tools import tool
from app.base.chat_parts import ChatPart, Turn
from app.i18n import en
from app.resources import categories, chat_fix, chat_ledger, chat_levels
from app.resources.chat_fix import FixRequest
from app.resources.chat_ledger import LogRequest

# What the model says -> the ledger's entry types.
ENTRY_TYPES = {"used": "use", "added": "add", "reading": "reading"}


class ResourcesChat(ChatPart):
    position = 20

    def tools(self, db: Session, turn: Turn) -> list[BaseTool]:
        resources = categories.list_active(db)
        if not resources:
            return []
        member, now, tz = turn.member, turn.now, turn.tz

        def resource_levels(resource: str = "") -> str:
            """How much there is of a shared resource, when it was last measured, whether \
it is running low and when it may run out. Without a resource, one short line for each.

            Args:
                resource: The resource the member asks about, e.g. "firewood". Empty for all.
            """
            question = chat_levels.Question("levels", resource or None)
            return chat_levels.answer(db, question, now, tz)

        def log_entry(
            resource: str,
            what_happened: Literal["used", "added", "reading"],
            amount: float,
            unit: str = "",
            day: Literal["today", "yesterday", ""] = "",
            time: str = "",
            note: str = "",
        ) -> str:
            """Write down in the ledger what a member tells you they used up of a resource, \
added to it, or measured is there now (a reading). It is written down at once, in the \
name of the member who is writing.

            Args:
                resource: Which resource, e.g. "water".
                what_happened: used (taken, burned, consumed), added (delivered,
                    refilled), or reading (how much there is now).
                amount: The number the member gave.
                unit: The unit the member gave, if any, e.g. "l".
                day: Only if the member said which day: today or yesterday. Empty
                    otherwise; it is then now.
                time: Only if the member said a time, as HH:MM. Empty otherwise.
                note: A short note in the member's own words, if they gave one.
            """
            request = LogRequest(
                resource=resource,
                entry_type=ENTRY_TYPES.get(what_happened),
                amount=amount,
                unit=unit or None,
                day=day or None,
                time=time or None,
                note=note or None,
            )
            return chat_ledger.log(db, member, request, now=now, tz=tz)

        def correct_entry(
            entry_number: int = 0,
            resource: str = "",
            correct_amount: float = 0,
            unit: str = "",
            undo: bool = False,
        ) -> str:
            """Correct the amount of an entry written down earlier, or undo it. Without an \
entry number it is the member's own last entry (of that resource, if one is given).

            Args:
                entry_number: The entry's number (#42), if the member gave it.
                resource: The resource of the entry, if no number is given.
                correct_amount: What the amount should have been.
                unit: The unit of the correct amount, if the member gave one.
                undo: True to undo the entry instead of correcting it.
            """
            request = FixRequest(
                entry_ref=entry_number or None,
                amount=None if undo else correct_amount,
                resource=resource or None,
                unit=unit or None,
                undo=undo,
            )
            return chat_fix.fix(db, member, request, now=now, tz=tz)

        def recent_entries(resource: str, count: int = chat_levels.HISTORY_DEFAULT) -> str:
            """The last entries written down for a resource: who, when, how much, and their \
numbers.

            Args:
                resource: Which resource, e.g. "firewood".
                count: How many entries, 1 to 20.
            """
            question = chat_levels.Question("history", resource, max(1, min(count, 20)))
            return chat_levels.answer(db, question, now, tz)

        log = tool(log_entry)
        named = ", ".join(f"{c.name} ({c.unit})" for c in resources)
        log.description += " " + en.CHAT_LEDGER_RESOURCES.format(resources=named)
        return [tool(resource_levels), log, tool(correct_entry), tool(recent_entries)]

    def look_up(self, db: Session, turn: Turn, words: str) -> list[str]:
        category = chat_ledger.resolve(db, words)
        if category is None:
            return []
        return [chat_levels.levels_reply(db, category, turn.now)]


CHAT = ResourcesChat()
