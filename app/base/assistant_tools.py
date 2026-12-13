"""How a feature hands the model a tool.

A tool is a plain function with type hints and a docstring: the model reads the name,
the first part of the docstring as what the tool does, and the `Args:` section as what
each value means. Write all three for a reader who has never seen COMMONS.

The function runs on the request's own thread, one call at a time, because it uses the
request's database session. It returns what happened in code's own words.

A value that can only be one of a few, such as a place to sleep, is given as
`choices`: the model is shown the list and can write nothing else, and a call that
still doesn't fit is answered with what was wrong, so the model can try again.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any, Literal

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, create_model


def tool(
    function: Callable[..., Any],
    *,
    return_direct: bool = False,
    choices: dict[str, tuple[str, ...]] | None = None,
) -> BaseTool:
    """`function` as a tool. `return_direct`: its result is the reply, word for word.
    `choices`: for a text value, the only words it may be."""
    if inspect.iscoroutinefunction(function):
        made = StructuredTool.from_function(
            coroutine=function, parse_docstring=True, return_direct=return_direct
        )
    else:

        @functools.wraps(function)
        async def run(*args: Any, **kwargs: Any) -> str:
            return function(*args, **kwargs)

        made = StructuredTool.from_function(
            func=function, coroutine=run, parse_docstring=True, return_direct=return_direct
        )
    if choices:
        made.args_schema = _only(made.args_schema, choices)
    return made


def _only(schema: type[BaseModel], choices: dict[str, tuple[str, ...]]) -> type[BaseModel]:
    """`schema` with each value in `choices` limited to its words."""
    fields = {}
    for name, words in choices.items():
        field = schema.model_fields[name]
        fields[name] = (Literal[words], field)
    return create_model(schema.__name__, __base__=schema, **fields)
