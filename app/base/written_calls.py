"""Tool calls the model wrote as plain text.

SmolLM3 marks a tool call with its special <tool_call> token, and llama-server only
reads calls marked that way. Often the model writes the very same call without the
token: a bare {"name": ..., "arguments": ...} object, sometimes inside <tools> tags,
after a few words, or as a Python dict. That is still the model's decision, so it is
read as the call it is, not sent to the member as an answer. Only calls to tools the
model was given are read; anything else stays text.
"""

from __future__ import annotations

import ast
import json
import uuid
from typing import Any

from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain_core.messages import AIMessage
from langchain_core.messages.tool import ToolCall
from langgraph.runtime import Runtime


def written_calls(text: str, tool_names: set[str]) -> list[ToolCall]:
    """Every call to one of `tool_names` written in `text`, in order."""
    found: list[ToolCall] = []
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        data, end = _read_object(decoder, text, start)
        call = _as_call(data, tool_names)
        if call is not None:
            found.append(call)
            start = text.find("{", end)
        else:
            start = text.find("{", start + 1)
    return found


def _read_object(decoder: json.JSONDecoder, text: str, start: int) -> tuple[Any, int]:
    try:
        return decoder.raw_decode(text, start)
    except ValueError:
        pass
    # A Python dict ({'name': 'vote', ...}): the smallest balanced span that parses.
    depth = 0
    for i in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            try:
                return ast.literal_eval(text[start : i + 1]), i + 1
            except (ValueError, SyntaxError):
                return None, i + 1
    return None, len(text)


def _as_call(data: Any, tool_names: set[str]) -> ToolCall | None:
    if not isinstance(data, dict) or data.get("name") not in tool_names:
        return None
    args = data.get("arguments", data.get("parameters", {}))
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return None
    if not isinstance(args, dict):
        return None
    return ToolCall(name=data["name"], args=args, id=f"call_{uuid.uuid4().hex[:12]}")


class WrittenToolCalls(AgentMiddleware):
    """Turns a reply that is really a tool call into that tool call."""

    def __init__(self, tool_names: set[str]) -> None:
        super().__init__()
        self._names = tool_names

    def after_model(self, state: AgentState, runtime: Runtime) -> dict[str, Any] | None:
        last = state["messages"][-1]
        if not isinstance(last, AIMessage) or last.tool_calls:
            return None
        calls = written_calls(last.text, self._names)
        if not calls:
            return None
        return {"messages": [AIMessage(content="", tool_calls=calls, id=last.id)]}
