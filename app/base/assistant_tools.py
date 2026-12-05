"""What the model can do in a chat: one plain line per tool, and the form of its choice.

The model reads the chat, says in one sentence what the member means, and picks one
tool. That is all it is told: no rules for particular situations. The Base has the
tools to talk, to take up an offer and to change the member's own name; the features
that are on add theirs (`ChatPart.tools`, app/base/chat_parts.py).

llama.cpp turns `step_schema` into a grammar, so the model can only name resources,
things and votes that exist. What it picks is still only a proposal: code checks it
against the member's own words and acts with the member's rights.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

REPLY = "reply"
CONFIRM = "confirm"
SET_DISPLAY_NAME = "set_display_name"


def text(limit: int) -> dict[str, Any]:
    return {"type": "string", "maxLength": limit}


def optional(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


def one_of(values: Sequence[Any]) -> dict[str, Any]:
    return {"enum": list(values)}


NUMBER = {"type": "integer", "minimum": 1, "maximum": 999_999_999}

YES_OR_NO = {
    "type": "object",
    "properties": {"answer": one_of(["yes", "no"])},
    "required": ["answer"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Tool:
    name: str
    does: str
    slots: dict[str, Any] = field(default_factory=dict)
    # False for tools that only show something: left out when talking was the wrong choice.
    changes: bool = True


def available(
    feature_tools: Iterable[Tool],
    *,
    has_offer: bool = False,
    must_act: bool = False,
    without: frozenset[str] = frozenset(),
) -> list[Tool]:
    """The tools for this step. `must_act`: only those that change something, for when
    talking was the wrong choice. `without`: tools that led nowhere with the member's
    last messages."""
    found = []
    if not must_act:
        found.append(
            Tool(
                REPLY,
                "Talk: answer a question, chat, or ask the member about something unclear "
                "or missing.",
                changes=False,
            )
        )
    if has_offer:
        found.append(Tool(CONFIRM, "Do what COMMONS just offered, when the member agrees to it."))
    found += [t for t in feature_tools if t.changes or not must_act]
    if not must_act:
        found.append(
            Tool(SET_DISPLAY_NAME, "Change the member's own name.", {"display_name": text(100)})
        )
    return [t for t in found if t.name not in without]


def names(tools: Iterable[Tool]) -> set[str]:
    return {t.name for t in tools}


def described(tools: Iterable[Tool]) -> str:
    return "\n".join(f"- {t.name}: {t.does}" for t in tools)


def step_schema(tools: Iterable[Tool], member_name: str) -> dict[str, Any]:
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
            for t in tools
        ]
    }
