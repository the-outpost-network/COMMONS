"""Chat assistant: a member writes, the local model works out what to do, step by step.

The model reads the chat and decides on its own: it can look things up, act through a
tool, look again at what the tool said, and answer when it has what it needs. This is
LangChain's agent loop (`create_agent`); the model is SmolLM3 on llama-server, reached
through its OpenAI-compatible API.

Every tool acts as the member who is writing, through the same services as the web
pages, with the same rights checks. The Base's own tools look things up, read the
community's guide, give the weather, show the member's profile and change their name;
the features that are on add theirs through their `chat` part (app/base/chat_parts.py).

COMMONS also writes to members when nobody asked: a vote opens, a rental ends, water
runs low. The app says what happened and to whom (app/notifications/), and the same
agent writes the message in its own words, after the chat so far (`write_message`).
Nobody asked it to do anything then, so it may only look things up.

Text from members goes only into human messages, never into the system prompt.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

import openai
from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.errors import GraphRecursionError
from sqlalchemy.orm import Session

from app.base import community, community_room, decision_log, features, members
from app.base.assistant_context import Chat, situation
from app.base.assistant_tools import tool
from app.base.chat_parts import ChatPart, Turn
from app.base.config import Settings
from app.base.matrix_admin import MatrixAdminError
from app.base.models import AuthEvent, User, utcnow
from app.base.weather import Forecast, describe
from app.base.written_calls import WrittenToolCalls
from app.i18n import en

log = logging.getLogger("commons.assistant")

# The chat so far, as the bot reads it from the Matrix room (reminders included).
HISTORY_MESSAGES = 10
MAX_REPLY_CHARS = 1500
# Model turns per message. Each is a call to the model, slow on a CPU.
MAX_STEPS = 6
# The Base's tools that only read, for messages nobody asked for.
LOOK_UP_TOOLS = ("look_up", "community_guide", "weather")
# SmolLM3 can emit an (empty) reasoning block even in /no_think mode.
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


class DisplayNames(Protocol):
    async def get_display_name(self, user_id: str) -> str | None: ...
    async def set_display_name(self, user_id: str, name: str) -> None: ...


class Weather(Protocol):
    enabled: bool
    forecast: Forecast | None


class SlidingWindowLimit:
    """At most `limit` events per key within `window` seconds."""

    def __init__(
        self,
        limit: int,
        window: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = 10_000,
    ) -> None:
        self._limit = limit
        self._window = window
        self._clock = clock
        self._max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        now = self._clock()
        hits = self._hits.get(key)
        if hits is None:
            if len(self._hits) >= self._max_keys:
                self._hits.clear()
            hits = self._hits[key] = deque()
        while hits and now - hits[0] >= self._window:
            hits.popleft()
        if len(hits) >= self._limit:
            return False
        hits.append(now)
        return True


def final_reply(messages: list) -> str:
    """The reply to the member: the model's last message, or the last tool's answer
    when that tool answers the member itself (a ballot's confirmation)."""
    last = messages[-1] if messages else None
    text = last.text if isinstance(last, AIMessage | ToolMessage) else ""
    text = _THINK.sub("", text).strip()
    if len(text) > MAX_REPLY_CHARS:
        text = text[:MAX_REPLY_CHARS].rstrip() + " …"
    return text


class Assistant:
    """One per app process (the app runs with one worker). It keeps nothing between
    messages: the chat itself, read from the Matrix room, is the memory."""

    def __init__(
        self,
        settings: Settings,
        model: BaseChatModel,
        names: DisplayNames | None,
        weather: Weather | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        signer: decision_log.Signer | None = None,
    ) -> None:
        self._s = settings
        self._signer = signer
        self._model = model
        self._names = names
        self._weather = weather
        self._limit = SlidingWindowLimit(settings.assistant_rate_per_minute, clock=clock)
        self._locks: dict[str, asyncio.Lock] = {}

    async def handle(
        self,
        db: Session,
        sender: str,
        room_id: str,
        text: str,
        history: list[dict[str, str]] | None = None,
        *,
        direct: bool = False,
        quoted: str = "",
    ) -> str:
        """Answer one message from `sender` (a Matrix user id). Always returns a reply.

        `history` is the chat before this message as the bot read it from the
        Matrix room, oldest first, reminders included: {"role": "user" (the sender),
        "assistant" (COMMONS) or "other" (someone else in a shared room, with "name"),
        "content": text}. `direct`: a 1:1 chat with the bot. `quoted`: the message this
        one replies to.
        """
        # Every account on this homeserver is a member; new accounts join here.
        member = members.ensure_member(db, sender, self._s.matrix_server_name)
        if member is None or not member.is_active:
            return en.ASSISTANT_NOT_A_MEMBER
        db.commit()  # keep a membership that was just created, whatever happens next

        text = text.strip()
        if len(text) > self._s.assistant_max_chars:
            return en.ASSISTANT_TOO_LONG.format(limit=self._s.assistant_max_chars)
        if not self._limit.allow(sender):
            return en.ASSISTANT_RATE_LIMITED
        if community_room.asks_to_set_room(text) and self._signer is not None:
            # Configuration: an admin check, never the model.
            return community_room.set_room(db, self._signer, member, room_id, channel="matrix")

        parts = sorted(features.parts(db, "chat"), key=lambda p: p.position)
        hist = list(history or [])
        for part in parts:
            hist = part.without_secrets(hist)
        if any(part.hides(quoted) for part in parts):
            quoted = ""
        chat = Chat(hist[-HISTORY_MESSAGES:], text, quoted)
        turn = Turn(
            member=member,
            room_id=room_id,
            direct=direct,
            now=utcnow(),
            tz=ZoneInfo(self._s.timezone),
            signer=self._signer,
        )
        async with self._locks.setdefault(room_id, asyncio.Lock()):
            tools = self._tools(db, turn, parts) + [t for p in parts for t in p.tools(db, turn)]
            agent = create_agent(
                self._model,
                tools=tools,
                middleware=[WrittenToolCalls({t.name for t in tools})],
                system_prompt=en.ASSISTANT_SYSTEM_PROMPT,
            )
            try:
                result = await agent.ainvoke(
                    {"messages": chat.messages(situation(turn.now, turn.tz, direct=direct))},
                    # Three graph steps per model turn: the model, reading written
                    # calls (written_calls.py) and the tools.
                    {"recursion_limit": 3 * MAX_STEPS},
                )
            except GraphRecursionError:
                db.rollback()
                return en.ASSISTANT_TOO_MANY_STEPS
            except openai.APIError as e:
                db.rollback()
                log.warning("the model did not answer: %s", type(e).__name__)  # never the text
                return en.ASSISTANT_LLM_UNAVAILABLE
        return final_reply(result["messages"]) or en.ASSISTANT_NOT_UNDERSTOOD

    async def write_message(
        self,
        db: Session,
        facts: str,
        *,
        member: User | None,
        history: list[dict[str, str]] | None = None,
    ) -> str | None:
        """A message COMMONS sends by itself, about what `facts` says happened.

        To `member` in their private chat with the bot, or, without one, to the
        COMMONS room. `history` is that chat so far, oldest first (as for `handle`).
        None if the model could not write it now; it is asked again later.
        """
        parts = sorted(features.parts(db, "chat"), key=lambda p: p.position)
        hist = list(history or [])
        for part in parts:
            hist = part.without_secrets(hist)
        now = utcnow()
        tz = ZoneInfo(self._s.timezone)
        local = now.astimezone(tz)
        if member is not None:
            name = member.display_name or en.ASSISTANT_MEMBER
            where = en.NOTIFY_DIRECT.format(name=name)
            news = en.NOTIFY_NEWS_DIRECT.format(name=name, facts=facts)
        else:
            where = en.NOTIFY_ROOM
            news = en.NOTIFY_NEWS_ROOM.format(facts=facts)
        earlier = Chat(hist[-HISTORY_MESSAGES:], news).earlier_lines()
        prompt = en.NOTIFY_EARLIER.format(earlier=earlier, news=news) if earlier else news
        when = en.ASSISTANT_NOW.format(
            now=f"{local:%A} {local.day} {local:%B %Y, %H:%M}", where=where
        )
        tools = self._looking_up(db, member, parts, now, tz)
        agent = create_agent(
            self._model,
            tools=tools,
            middleware=[WrittenToolCalls({t.name for t in tools})],
            system_prompt=en.ASSISTANT_SYSTEM_PROMPT,
        )
        key = member.matrix_user_id if member is not None else "room"
        async with self._locks.setdefault(f"message:{key}", asyncio.Lock()):
            try:
                result = await agent.ainvoke(
                    {"messages": [HumanMessage(f"{when}\n\n{prompt}")]},
                    {"recursion_limit": 3 * MAX_STEPS},
                )
            except (GraphRecursionError, openai.APIError) as e:
                db.rollback()
                log.info("no message from the model yet: %s", type(e).__name__)
                return None
        return final_reply(result["messages"]) or None

    def _looking_up(
        self,
        db: Session,
        member: User | None,
        parts: list[ChatPart],
        now: datetime,
        tz: ZoneInfo,
    ) -> list[BaseTool]:
        """Nobody asked for anything: only the tools that look things up."""
        turn = Turn(
            member=member, room_id="", direct=member is not None, now=now, tz=tz, signer=None
        )
        return [t for t in self._tools(db, turn, parts) if t.name in LOOK_UP_TOOLS]

    # --- the Base's tools ------------------------------------------------------

    def _tools(self, db: Session, turn: Turn, parts: list[ChatPart]) -> list[BaseTool]:
        member = turn.member

        def look_up(words: str) -> str:
            """Everything COMMONS knows about something named in the chat: a thing to rent \
and who has it or had it last, a resource and how much is left, a vote and what it is \
about.

            Args:
                words: The name of what to look up, as the member wrote it, e.g. "saw" or
                    "water".
            """
            facts = [fact for part in parts for fact in part.look_up(db, turn, words)]
            return "\n".join(facts) or en.ASSISTANT_KNOWS_NOTHING.format(words=words)

        def community_guide(topic: str = "") -> str:
            """The community's own guide to the place: how things work here, house rules, \
chores, waste and recycling, travel and more.

            Args:
                topic: What the member wants to know about, e.g. "cardboard". Empty for
                    the list of topics.
            """
            return guide(db, topic)

        async def my_profile() -> str:
            """The member's own name, roles, contributions to the community and badges."""
            return await self._profile(db, member)

        async def change_my_name(new_name: str) -> str:
            """Change the name the member is shown with, in COMMONS and in the chat. Only \
the member's own name.

            Args:
                new_name: The new name, exactly as the member wants it.
            """
            return await self._set_display_name(db, member, new_name)

        def weather() -> str:
            """The weather forecast for the property."""
            return self._weather_reply()

        found = [tool(look_up), tool(community_guide), tool(my_profile), tool(change_my_name)]
        if self._weather is not None and self._weather.enabled:
            found.append(tool(weather))
        return found

    def _weather_reply(self) -> str:
        """The forecast for the community's location. Code writes every number."""
        if self._weather is None or not self._weather.enabled:
            return en.WEATHER_NOT_CONFIGURED
        return describe(
            self._weather.forecast,
            self._s.weather_place,
            datetime.now(UTC),
            ZoneInfo(self._s.timezone),
        )

    async def _profile(self, db: Session, member: User) -> str:
        # Matrix is the source of truth for the name; refresh COMMONS' copy.
        if self._names is not None:
            try:
                name = await self._names.get_display_name(member.matrix_user_id)
            except MatrixAdminError:
                pass
            else:
                if members.store_display_name(db, member, name):
                    db.commit()
        profile = en.ASSISTANT_PROFILE.format(
            name=member.display_name or en.ASSISTANT_NO_NAME,
            # The localpart, not the full id: Element turns "@name:server" into a mention.
            account=member.matrix_user_id.removeprefix("@").split(":", 1)[0],
            roles=", ".join(member.role_names),
        )
        answers = features.parts(db, "my_contributions")
        if not answers:
            return profile
        contributions = answers[0](db, member, f"{self._s.public_url}/me")
        db.commit()
        return f"{profile}\n{contributions}"

    async def _set_display_name(self, db: Session, member: User, raw: str) -> str:
        """Change the sender's own display name (and only theirs)."""
        try:
            name = members.clean_display_name(raw)
        except members.MemberError:
            return en.ASSISTANT_NAME_INVALID.format(limit=members.DISPLAY_NAME_MAX)
        if name == member.display_name:
            return en.ASSISTANT_NAME_UNCHANGED.format(name=name)
        if self._names is None:
            return en.ASSISTANT_NAME_UNAVAILABLE
        # Matrix first: if that fails, nothing changes anywhere.
        try:
            await self._names.set_display_name(member.matrix_user_id, name)
        except MatrixAdminError:
            return en.ASSISTANT_NAME_UNAVAILABLE
        members.store_display_name(db, member, name)
        db.add(
            AuthEvent(kind="display_name_changed", user_id=member.id, channel="matrix", ts=utcnow())
        )
        db.commit()
        return en.ASSISTANT_NAME_CHANGED.format(name=name)


def guide(db: Session, topic: str | None) -> str:
    """The guide's topics, or what it says about one of them."""
    topics = [
        t for t in community.get(db, community.GUIDE_KEY) or [] if t.get("title") and t.get("text")
    ]
    if not topics:
        return en.ASSISTANT_NO_GUIDE
    titles = ", ".join(t["title"] for t in topics)
    if not topic:
        return en.ASSISTANT_GUIDE_TOPICS.format(topics=titles)
    words = set(re.findall(r"\w{4,}", topic.casefold()))
    found = [
        f"{t['title']}: {t['text']}"
        for t in topics
        if words & set(re.findall(r"\w{4,}", f"{t['title']} {t['text']}".casefold()))
    ]
    return "\n\n".join(found) or en.ASSISTANT_GUIDE_NO_TOPIC.format(topic=topic, topics=titles)
