"""The client for the local llama.cpp `llama-server` (OpenAI-compatible API).

`chat_model` is what the assistant's agent loop talks to, for replies and for the
messages COMMONS sends by itself. It only ever talks to the server on the internal
Docker network. Message text is personal data, so nothing here logs it.
"""

from __future__ import annotations

import httpx
from langchain_openai import ChatOpenAI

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
