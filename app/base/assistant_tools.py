"""How a feature hands the model a tool.

A tool is a plain function with type hints and a docstring: the model reads the name,
the first part of the docstring as what the tool does, and the `Args:` section as what
each value means. Write all three for a reader who has never seen COMMONS.

The function runs on the request's own thread, one call at a time, because it uses the
request's database session. It returns what happened in code's own words.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool


def tool(function: Callable[..., Any], *, return_direct: bool = False) -> BaseTool:
    """`function` as a tool. `return_direct`: its result is the reply, word for word."""
    if inspect.iscoroutinefunction(function):
        return StructuredTool.from_function(
            coroutine=function, parse_docstring=True, return_direct=return_direct
        )

    @functools.wraps(function)
    async def run(*args: Any, **kwargs: Any) -> str:
        return function(*args, **kwargs)

    return StructuredTool.from_function(
        func=function, coroutine=run, parse_docstring=True, return_direct=return_direct
    )
