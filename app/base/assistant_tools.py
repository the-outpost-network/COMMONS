"""What the model can do in a chat: one plain line per tool, and the form of its choice.

The model reads the chat, says in one sentence what the member means, and picks one
tool. That is all it is told: no rules for particular situations. To teach COMMONS
something new, add a tool here and the code that carries it out in `app/base/assistant.py`.

llama.cpp turns `step_schema` into a grammar, so the model can only name resources,
things and votes that exist. What it picks is still only a proposal: code checks it
against the member's own words and acts with the member's rights.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

REPLY = "reply"
CONFIRM = "confirm"
VOTE = "vote_on_open_proposal"
PROPOSE = "create_new_proposal"


def _text(limit: int) -> dict[str, Any]:
    return {"type": "string", "maxLength": limit}


def _optional(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


def _one_of(values: Sequence[Any]) -> dict[str, Any]:
    return {"enum": list(values)}


_NUMBER = {"type": "integer", "minimum": 1, "maximum": 999_999_999}


# Words a model can't mix up -> the ledger's types.
ENTRY_TYPES = {"used_up": "use", "added": "add", "how_much_there_is_now": "reading"}

YES_OR_NO = {
    "type": "object",
    "properties": {"answer": _one_of(["yes", "no"])},
    "required": ["answer"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Choices:
    """What exists right now, so the model can't name anything else."""

    resources: Sequence[str] = ()
    things: Sequence[str] = ()
    vote_ids: Sequence[int] = ()
    vote_options: Sequence[str] = ()
    vote_types: Sequence[str] = ()
    has_offer: bool = False
    # Only the tools that change something, for when talking was the wrong choice.
    must_act: bool = False
    # Tools that led nowhere with the member's last messages.
    without: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Tool:
    name: str
    does: str
    slots: dict[str, Any] = field(default_factory=dict)


def tools(c: Choices) -> list[Tool]:
    return [t for t in _all_tools(c) if t.name not in c.without]


def _all_tools(c: Choices) -> list[Tool]:
    found = [
        Tool(
            REPLY,
            "Talk: answer a question, chat, or ask the member about something unclear or missing.",
        )
    ]
    if c.must_act:
        found = []
    if c.has_offer:
        found.append(Tool(CONFIRM, "Do what COMMONS just offered, when the member agrees to it."))
    if c.vote_ids:
        found.append(
            Tool(
                VOTE,
                "Record the member's vote, when they agree or disagree with it or pick an option.",
                {
                    "vote_ref": _one_of(c.vote_ids),
                    "vote_choice": _one_of(c.vote_options),
                },
            )
        )
    if c.vote_types:
        found.append(
            Tool(
                PROPOSE,
                "Ask all members something new, so that they can vote on it.",
                {
                    "question": _text(140),
                    "options": _optional({"type": "array", "items": _text(80), "maxItems": 6}),
                    "vote_type": _one_of(c.vote_types),
                    "reason_the_member_gave": _optional(_text(160)),
                    "amount": _optional({"type": "number"}),
                },
            )
        )
    if c.resources:
        resource = _one_of(c.resources)
        amount = _optional({"type": "number"})
        unit = _optional(_text(20))
        found += [
            Tool(
                "log_entry",
                "Write down that some of a resource was used up, that some was added, or how much "
                "there is now.",
                {
                    "resource": resource,
                    "entry_type": _one_of(ENTRY_TYPES),
                    "amount": amount,
                    "unit": unit,
                    "day": _one_of(["today", "yesterday"]),
                    "time": _optional({"type": "string", "pattern": "^[0-9]{1,2}:[0-9]{2}$"}),
                    "note": _optional(_text(140)),
                },
            ),
            Tool(
                "correct_entry",
                "Correct the amount of something written down earlier, or undo it.",
                {
                    "resource": _optional(resource),
                    "entry_ref": _optional(_NUMBER),
                    "amount": amount,
                    "unit": unit,
                },
            ),
            Tool(
                "show_history",
                "Show the list of the last entries written down for a resource.",
                {"resource": resource, "count": {"type": "integer", "minimum": 1, "maximum": 20}},
            ),
        ]
    if c.things:
        thing = {"bookable": _one_of(c.things)}
        found += [
            Tool(
                "book",
                "Reserve or take a thing for the member.",
                {
                    **thing,
                    "note": _optional(_text(140)),
                    "destination": _optional(_text(100)),
                },
            ),
            Tool(
                "change_booking",
                "Change until when the member has a thing.",
                thing,
            ),
            Tool("return_item", "Note that the member brought a thing back.", thing),
            Tool(
                "cancel_booking",
                "Cancel one of the member's bookings.",
                {**thing, "booking_ref": _optional(_NUMBER)},
            ),
        ]
    if c.must_act:
        return [t for t in found if t.name != "show_history"]
    found += [
        Tool(
            "set_display_name",
            "Change the member's own name.",
            {"display_name": _text(100)},
        ),
    ]
    return found


def names(c: Choices) -> set[str]:
    return {t.name for t in tools(c)}


def described(c: Choices) -> str:
    return "\n".join(f"- {t.name}: {t.does}" for t in tools(c))


def step_schema(c: Choices, member_name: str) -> dict[str, Any]:
    """One step: what the member means, then one tool with its own slots.

    Saying the meaning first makes a small model read the message before it acts.
    """
    meaning = {
        "type": "string",
        "pattern": f"^{re.escape(member_name)} [a-zA-Z0-9 ,.'#:/()-]{{8,140}}$",
    }
    return {
        "anyOf": [
            {
                "type": "object",
                "properties": {"meaning": meaning, "tool": {"const": t.name}, **t.slots},
                "required": ["meaning", "tool", *t.slots],
                "additionalProperties": False,
            }
            for t in tools(c)
        ]
    }
