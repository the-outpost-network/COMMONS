"""Clients for the local llama.cpp `llama-server` (OpenAI-compatible API).

`chat_model` is what the assistant's agent loop talks to; `LLMClient` asks for one
short JSON answer (the opening lines of vote messages). Both only ever talk to the
server on the internal Docker network. Message text is personal data, so nothing here
logs it.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx
from langchain_openai import ChatOpenAI

# SmolLM3 can emit an (empty) reasoning block even in /no_think mode.
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


# Low: the same message in the same chat should lead to the same steps.
TEMPERATURE = 0.1
MAX_TOKENS = 400
TIMEOUT_S = 180.0


def chat_model(http: httpx.AsyncClient, base_url: str, api_key: str) -> ChatOpenAI:
    """The model for the agent loop. llama-server serves one model, whatever the name."""
    return ChatOpenAI(
        model="local",
        base_url=base_url.rstrip("/") + "/v1",
        # The OpenAI client wants a key; llama-server started without one ignores it.
        # Never empty, so no OPENAI_API_KEY from the environment is picked up instead.
        api_key=api_key or "none",
        http_async_client=http,
        temperature=TEMPERATURE,
        max_tokens=MAX_TOKENS,
        timeout=TIMEOUT_S,
        max_retries=0,
    )


class LLMError(Exception):
    """The model server is down, slow or answered something unusable."""


class LLMClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        base_url: str,
        api_key: str,
        *,
        max_tokens: int = MAX_TOKENS,
        timeout_s: float = TIMEOUT_S,
    ) -> None:
        self._http = http
        self._url = base_url.rstrip("/") + "/v1/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._max_tokens = max_tokens
        self._timeout = timeout_s

    async def complete_json(
        self, messages: list[dict[str, str]], schema: dict[str, Any]
    ) -> dict[str, Any]:
        """Ask for one JSON object. llama.cpp turns the schema into a grammar, so
        the model can only produce JSON of this shape; the caller still validates it."""
        content = await self._complete(
            messages,
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "answer", "strict": True, "schema": schema},
            },
        )
        try:
            data = json.loads(content)
        except ValueError as e:
            raise LLMError("malformed response") from e
        if not isinstance(data, dict):
            raise LLMError("malformed response")
        return data

    async def complete_text(self, messages: list[dict[str, str]]) -> str:
        """Ask for an answer in plain words."""
        content = await self._complete(messages)
        if not content:
            raise LLMError("empty response")
        return content

    async def _complete(self, messages: list[dict[str, str]], **extra: Any) -> str:
        body = {
            "messages": messages,
            "max_tokens": self._max_tokens,
            "temperature": TEMPERATURE,
            "top_p": 0.95,
            "stream": False,
            **extra,
        }
        try:
            resp = await self._http.post(
                self._url, json=body, headers=self._headers, timeout=self._timeout
            )
        except httpx.HTTPError as e:
            raise LLMError(f"request failed: {type(e).__name__}") from e
        if resp.status_code != 200:
            raise LLMError(f"status {resp.status_code}")
        try:
            return _THINK.sub("", resp.json()["choices"][0]["message"]["content"]).strip()
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise LLMError("malformed response") from e
