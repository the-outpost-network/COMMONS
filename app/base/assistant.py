"""Chat assistant: a member writes, the local model works out what they mean, code acts.

For every message:

1. **Understand.** The model reads the chat, says what the member means and picks one
   tool (`app/base/assistant_tools.py`), as JSON that llama.cpp holds to the tool's form.
2. **Act.** Code checks the proposal against the member's own words and carries it out
   as that member, through the same services as the web. One change per message. What
   the model had to guess is offered first ("Shall I ...?").
3. **Answer.** A change is confirmed in code's words. For everything else (a question,
   something missing, something refused) the model writes the answer from the chat, the
   community's guide and the current state (`app/base/assistant_context.py`).

The model is not told what to do in particular situations: it gets the context and the
tools, and decides. What must never happen is enforced here in code instead.

Text from members goes only into user turns, never into a system prompt. When the model
server is down, fixed phrasings (`parse_rules` and the features' own) still work.

The Base can talk, take up offers and change the member's own name. Everything else
a member can do in the chat comes from the features that are on, each through its
`chat` part (app/base/chat_parts.py): its tools, how it carries them out, its fixed
phrasings, its offers and what it adds to the current state.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base import (
    assistant_context,
    assistant_tools,
    community,
    community_room,
    decision_log,
    features,
    members,
)
from app.base.assistant_context import Chat
from app.base.chat_outcome import Outcome
from app.base.chat_parts import ChatPart, Turn
from app.base.chat_text import clipped, is_question
from app.base.config import Settings
from app.base.llm import LLMError
from app.base.matrix_admin import MatrixAdminError
from app.base.models import AuthEvent, Member, utcnow
from app.base.weather import Forecast, describe
from app.i18n import en

log = logging.getLogger("commons.assistant")

# The chat so far, as the bot reads it from the Matrix room (reminders included).
HISTORY_MESSAGES = 10
MAX_ROOMS = 500
MAX_REPLY_CHARS = 1500
# An offer ("Shall I book it? (yes/no)") waits this long for the answer.
PENDING_SECONDS = 600

_YES = re.compile(
    r"^(?:y|yes|yeah|yep|yup|yea|ya|jep|jup|ja|jo|yo|sure|ok|okay|k|please|yes,?\s+please"
    r"|do\s+it|book\s+it|go\s+ahead|confirm|correct|right|that'?s\s+right|\U0001f44d|\u2705)"
    r"\W*$",
    re.IGNORECASE,
)
_NO = re.compile(
    r"^(?:n|no|nope|nah|nein|nee|n\u00f6|no,?\s+thanks?|don'?t|cancel|never\s?mind|stop"
    r"|forget\s+it|leave\s+it|\U0001f44e|\u274c)\W*$",
    re.IGNORECASE,
)
_HELP = {"help", "!help", "?"}
# Only unambiguous phrasings ("call me later" is not a name change; the model decides that).
_SET_NAME = re.compile(
    r"^(?:please\s+)?(?:change|set|update)\s+my\s+(?:display\s+)?name\s+to\s+(?P<name>.+)$",
    re.IGNORECASE | re.DOTALL,
)
_SHOW_PROFILE = re.compile(
    r"^(?:who\s+am\s+i|what(?:'s|\s+is)\s+my\s+name|my\s+profile|whoami)\s*[?.!]*$",
    re.IGNORECASE,
)
# "my badges", "what have I contributed?": the member's own contribution summary.
_MY_CONTRIBUTIONS = re.compile(
    r"^(?:(?:show\s+(?:me\s+)?)?my\s+(?:badges|contributions|impact)"
    r"|what\s+(?:have\s+i|did\s+i)\s+(?:contribute|contributed|do\s+for\s+the\s+community)"
    r"|what\s+badges\s+do\s+i\s+have)\s*[?.!]*$",
    re.IGNORECASE,
)
# Short weather questions ("weather?", "what's the weather like tomorrow?"). Anything
# longer or less clear ("will it rain later?") goes to the model.
_WEATHER = re.compile(
    r"^(?:(?:how(?:'s|\s+is)|what(?:'s|\s+is))\s+the\s+)?(?:weather|forecast)"
    r"(?:\s+(?:like|today|tomorrow|now|forecast|at\s+the\s+outpost))*\s*[?.!]*$",
    re.IGNORECASE,
)


class ChatModel(Protocol):
    async def complete_json(
        self, messages: list[dict[str, str]], schema: dict[str, Any]
    ) -> dict[str, Any]: ...

    async def complete_text(self, messages: list[dict[str, str]]) -> str: ...


class DisplayNames(Protocol):
    async def get_display_name(self, user_id: str) -> str | None: ...
    async def set_display_name(self, user_id: str, name: str) -> None: ...


class Weather(Protocol):
    enabled: bool
    forecast: Forecast | None


@dataclass(frozen=True)
class Intent:
    """What the Base itself does for a message."""

    name: str
    about_someone_else: bool = False
    display_name: str | None = None


def parse_rules(text: str) -> Intent | None:
    """The fast path: exact phrasings that need no model."""
    if m := _SET_NAME.match(text):
        return Intent("set_display_name", display_name=m.group("name"))
    if _SHOW_PROFILE.match(text):
        return Intent("show_profile")
    if _MY_CONTRIBUTIONS.match(text):
        return Intent("my_contributions")
    if _WEATHER.match(text):
        return Intent("weather")
    return None


# Safety net for a small model: "Adelia's name", "his name", "their name"
# mean the request is about someone else, whatever the model said.
_OTHER_PERSON = re.compile(
    r"\b(?:(?!my\b|let\b|it\b|that\b|what\b|who\b|there\b|here\b)\w+['\u2019]s"
    r"|his|her|their)\s+(?:display\s+)?name\b",
    re.IGNORECASE,
)


def mentions_someone_else(text: str) -> bool:
    return bool(_OTHER_PERSON.search(text))


def intent_from_model(
    data: dict[str, Any], text: str = "", allowed: set[str] | None = None
) -> Intent | None:
    """Validate the model's proposal. Anything that isn't a tool it was given is ignored."""
    name = data.get("tool")
    if not isinstance(name, str) or (allowed is not None and name not in allowed):
        return None
    if name != assistant_tools.SET_DISPLAY_NAME:
        return Intent(name)
    display_name = clipped(data.get("display_name"), 100)
    if not display_name or display_name.casefold() not in text.casefold():
        return None  # only a name the member wrote
    return Intent(name, about_someone_else=mentions_someone_else(text), display_name=display_name)


def said_in_exchange(history: list[dict[str, str]], text: str) -> str:
    """The member's message, after their earlier ones that COMMONS asked back about.

    "I took some firewood" / "How much?" / "half a cubic metre" is one thing said in
    two messages. It ends where COMMONS stopped asking, so an amount from something
    already written down is never used again.
    """
    said = [text]
    turns = list(history)
    while (
        len(turns) >= 2
        and turns[-1].get("role") == "assistant"
        and turns[-1].get("content", "").rstrip().endswith("?")
        and turns[-2].get("role") == "user"
    ):
        said.append(turns[-2]["content"])
        turns = turns[:-2]
    return "\n".join(reversed(said))


# The model's answers never change anything, so one that says it did, or will, is wrong.
_DID = (
    r"(?:booked|reserved|logged|recorded|noted|cancell?ed|undone|corrected|updated|changed"
    r"|added|removed|marked|registered|voted|put\s+you\s+down)"
)
_WILL = (
    r"(?:book|reserve|create|open|start|log|record|note|cancel|undo|correct|update|change"
    r"|add|remove|mark|notify)"
)
_CLAIMS_A_CHANGE = re.compile(
    rf"\bI(?:'ve|\s+have|\s+just|\s+already|\s+now)*\s+(?:{_DID}|created|opened|started)\b"
    rf"|\bI(?:'ll|\s+will)\b[^.?!\n]{{0,40}}\b{_WILL}\b"
    rf"|\byou(?:'ve|\s+have)\s+(?:now\s+)?(?:voted|booked)\b"
    rf"|\b(?:has|have|is|are)\s+(?:now\s+|been\s+)+{_DID}\b"
    r"|\bis\s+now\s+back\b|\bthank(?:s|\s+you)\s+for\s+(?:your\s+vote|voting)\b",
    re.IGNORECASE,
)


def claims_a_change(answer: str) -> bool:
    return bool(_CLAIMS_A_CHANGE.search(answer.replace("\u2019", "'")))


# "Nora has the car, as noted in the current state.": the member sees no such thing.
_WHERE_FROM = re.compile(
    r",?\s+(?:as\s+per|as\s+(?:noted|mentioned|listed|shown|stated)\s+in)\s+the\s+"
    r"(?:current\s+state|notes|\w+\s+section)\b",
    re.IGNORECASE,
)
# Codes, phone numbers and links: never from a model's imagination.
_EXACT_FACTS = re.compile(r"https?://\S+|www\.\S+|\d{4,}")


def invents(answer: str, context: str) -> bool:
    return any(fact not in context for fact in _EXACT_FACTS.findall(answer))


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


class Assistant:
    """One per app process (the app runs with one worker).

    Conversation memory is per room, in RAM only, and bounded.
    """

    def __init__(
        self,
        settings: Settings,
        llm: ChatModel,
        names: DisplayNames | None,
        weather: Weather | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] | None = None,
        signer: decision_log.Signer | None = None,
    ) -> None:
        self._s = settings
        self._signer = signer
        self._llm = llm
        self._names = names
        self._weather = weather
        self._limit = SlidingWindowLimit(settings.assistant_rate_per_minute, clock=clock)
        tz = ZoneInfo(settings.timezone)
        self._now = now or (lambda: datetime.now(tz))
        self._locks: dict[str, asyncio.Lock] = {}
        self._clock = clock
        # An offer ("Shall I …? (yes/no)") waiting for this member's answer, per room.
        self._offers: OrderedDict[tuple[str, str], tuple[Any, float]] = OrderedDict()
        # What COMMONS asked for last, per room and member: (tool, what was missing).
        self._asked: OrderedDict[tuple[str, str], tuple[str, str]] = OrderedDict()

    # --- entry point ---------------------------------------------------------

    async def handle(
        self,
        db: Session,
        sender: str,
        room_id: str,
        text: str,
        history: list[dict[str, str]] | None = None,
        *,
        direct: bool = False,
        reply_to: str | None = None,
        quoted: str = "",
    ) -> str:
        """Answer one message from `sender` (a Matrix user id). Always returns a reply.

        `history` is the chat before this message as the bot read it from the
        Matrix room, oldest first, reminders included: {"role": "user" (the sender),
        "assistant" (COMMONS) or "other" (someone else in a shared room, with "name"),
        "content": text}. `direct`: a 1:1 chat with the bot, the only place a ballot is
        accepted. `quoted`: the message this one replies to.
        """
        # Every account on this homeserver is a member; new accounts join here.
        member = members.ensure_member(db, sender, self._s.matrix_server_name)
        if member is None or not member.is_active:
            return en.ASSISTANT_NOT_A_MEMBER
        db.commit()  # keep a membership that was just created, whatever happens next

        text = text.strip()
        parts = self._parts(db)
        hist = list(history or [])
        for part in parts:
            hist = part.without_secrets(hist)
        hist = hist[-HISTORY_MESSAGES:]
        if text.lower() in _HELP:
            return en.ASSISTANT_HELP
        if len(text) > self._s.assistant_max_chars:
            return en.ASSISTANT_TOO_LONG.format(limit=self._s.assistant_max_chars)
        if not self._limit.allow(sender):
            return en.ASSISTANT_RATE_LIMITED
        if community_room.asks_to_set_room(text) and self._signer is not None:
            # Configuration: rules and an admin check, never the model.
            return community_room.set_room(db, self._signer, member, room_id, channel="matrix")

        lock = self._locks.setdefault(room_id, asyncio.Lock())
        async with lock:
            key = (room_id, sender)
            if any(part.hides(quoted) for part in parts):
                quoted = ""
            chat = Chat(assistant_context.short_name(member), hist, text, quoted)
            turn = Turn(
                member=member,
                chat=chat,
                room_id=room_id,
                direct=direct,
                reply_to=reply_to,
                now=utcnow(),
                tz=ZoneInfo(self._s.timezone),
                signer=self._signer,
                said=said_in_exchange(hist, text),
            )
            offer = self._take_offer(key)
            if offer is not None and _NO.match(text):
                return self._declined(parts, offer)
            if offer is not None and _YES.match(text):
                accepted = self._accept(db, parts, turn, offer, by_model=False)
                return self._answered(key, accepted or Outcome(en.ASSISTANT_NOT_UNDERSTOOD))
            for part in parts:
                exact = await part.before_model(db, turn)
                if exact is not None:
                    return exact
            try:
                outcome = await self._next_step(db, parts, key, turn, offer)
            except LLMError as e:
                log.warning("the model did not pick a step: %s", e)  # never the message itself
                return await self._without_model(db, parts, key, turn)
            if outcome is not None and (outcome.done or outcome.pending is not None):
                return self._answered(key, outcome)
            problem = outcome.reply if outcome is not None else ""
            answer = await self._answer(db, parts, member, chat, problem, direct)
            if answer is not None:
                return answer
            # It said it did something, so it should have: once more, with a tool this time.
            if outcome is None:
                try:
                    _, outcome = await self._step(db, parts, turn, offer, must_act=True)
                except LLMError:
                    outcome = None
                if outcome is not None and (outcome.done or outcome.pending is not None):
                    return self._answered(key, outcome)
            return problem or en.ASSISTANT_NOTHING_CHANGED

    def _parts(self, db: Session) -> list[ChatPart]:
        """The chat parts of the features that are on, in the order their tools are listed."""
        return sorted(features.parts(db, "chat"), key=lambda part: part.position)

    # --- 1. understand -------------------------------------------------------

    async def _next_step(
        self,
        db: Session,
        parts: list[ChatPart],
        key: tuple[str, str],
        turn: Turn,
        offer: Any,
    ) -> Outcome | None:
        """One step; when it would ask the same thing again, another one.

        If what COMMONS asked for still isn't there after the member's reply, it
        misunderstood them, and asking again would only repeat the mistake. The same
        when it wants to act on something nobody mentioned.
        """
        asked = self._asked.pop(key, None)
        tool, first = await self._step(db, parts, turn, offer)
        if first is None or first.done or (first.pending is not None and not first.misread):
            return first
        if first.pending is None and is_question(turn.chat.text):
            return None  # a question wants an answer, not another try at doing something
        repeats = first.pending is None and asked == (tool, first.reply)
        if not first.misread and not repeats:
            self._remember_asked(key, tool, first)
            return first
        wrong = frozenset({tool})
        if first.misread:
            wrong = wrong.union(*(part.misread_tools(tool) for part in parts))
        try:
            # When it picked the wrong thing it did want to act: rather another action than talk.
            other, second = await self._step(
                db, parts, turn, offer, must_act=first.misread, without=wrong
            )
        except LLMError as e:
            log.warning("the model did not take a second look: %s", e)
            return first
        if second is not None and (second.done or second.pending is not None):
            return second
        if first.asks_first:
            return first  # only a doubt, and it asks before doing anything
        self._remember_asked(key, *((other, second) if second is not None else (tool, first)))
        return second

    def _remember_asked(self, key: tuple[str, str], tool: str, outcome: Outcome) -> None:
        self._asked[key] = (tool, outcome.reply)
        while len(self._asked) > MAX_ROOMS:
            self._asked.popitem(last=False)

    async def _step(
        self,
        db: Session,
        parts: list[ChatPart],
        turn: Turn,
        offer: Any,
        *,
        must_act: bool = False,
        without: frozenset[str] = frozenset(),
    ) -> tuple[str, Outcome | None]:
        """Understand the message and act on it: the tool, and what it led to (None when
        the message only needs an answer)."""
        step, owners = await self._understand(db, parts, turn, offer, must_act, without)
        intent = intent_from_model(step, turn.chat.text, set(owners))
        outcome = await self._carry_out(db, parts, turn, intent, step, owners, offer)
        return (intent.name if intent is not None else ""), outcome

    async def _understand(
        self,
        db: Session,
        parts: list[ChatPart],
        turn: Turn,
        offer: Any,
        must_act: bool,
        without: frozenset[str],
    ) -> tuple[dict[str, Any], dict[str, ChatPart | None]]:
        """The model's step, and which part each tool it was given belongs to (None: the
        Base's own)."""
        owners: dict[str, ChatPart | None] = {}
        feature_tools = []
        for part in parts:
            for tool in part.tools(db, turn.now):
                owners[tool.name] = part
                feature_tools.append(tool)
        tools = assistant_tools.available(
            feature_tools,
            has_offer=offer is not None,
            must_act=must_act,
            without=without,
        )
        transcript = turn.chat.transcript()
        note = next((n for part in parts if (n := part.offer_note(offer)) is not None), None)
        if offer is not None and note is not None:
            transcript = f"COMMONS: {note}\n\n{transcript}"
        names = assistant_context.names_in_use(db, turn.now, features.parts(db, "chat"), without)
        prompt = [
            {
                "role": "system",
                "content": en.ASSISTANT_UNDERSTAND_PROMPT.format(
                    tools=assistant_tools.described(tools)
                ),
            },
            {
                "role": "user",
                "content": en.ASSISTANT_UNDERSTAND_CHAT.format(
                    names=names, chat=transcript, member=turn.chat.member_name
                ),
            },
        ]
        schema = assistant_tools.step_schema(tools, turn.chat.member_name)
        step = await self._llm.complete_json(prompt, schema)
        return step, {t.name: owners.get(t.name) for t in tools}

    # --- 2. act: code decides ------------------------------------------------

    async def _carry_out(
        self,
        db: Session,
        parts: list[ChatPart],
        turn: Turn,
        intent: Intent | None,
        step: dict[str, Any],
        owners: dict[str, ChatPart | None],
        offer: Any,
    ) -> Outcome | None:
        """Do what the model proposed, as the member; None when it only wants to talk."""
        if intent is None or intent.name == assistant_tools.REPLY:
            return None
        if intent.name == assistant_tools.CONFIRM:
            if offer is None or is_question(turn.chat.text):
                return None
            return self._accept(db, parts, turn, offer, by_model=True)
        part = owners.get(intent.name)
        if part is not None:
            return part.carry_out(db, turn, step, offer)
        # The member's own name: code's words, as they are.
        return Outcome(await self._act(db, turn.member, intent), done=True)

    def _accept(
        self, db: Session, parts: list[ChatPart], turn: Turn, offer: Any, *, by_model: bool
    ) -> Outcome | None:
        """The member said yes: the part whose offer it is does it, with every check again."""
        for part in parts:
            outcome = part.accept(db, turn, offer, by_model=by_model)
            if outcome is not None:
                return outcome
        return None

    def _declined(self, parts: list[ChatPart], offer: Any) -> str:
        for part in parts:
            reply = part.declined(offer)
            if reply is not None:
                return reply
        return en.ASSISTANT_NOTHING_CHANGED

    def _take_offer(self, key: tuple[str, str]) -> Any:
        """The open offer, if any. It lapses with the member's next message."""
        offer, expires = self._offers.pop(key, (None, 0.0))
        return offer if self._clock() <= expires else None

    def _answered(self, key: tuple[str, str], outcome: Outcome) -> str:
        if outcome.pending is not None:
            self._offers[key] = (outcome.pending, self._clock() + PENDING_SECONDS)
            while len(self._offers) > MAX_ROOMS:
                self._offers.popitem(last=False)
        return outcome.reply

    # --- 3. answer -----------------------------------------------------------

    async def _answer(
        self,
        db: Session,
        parts: list[ChatPart],
        member: Member,
        chat: Chat,
        problem: str,
        direct: bool,
    ) -> str | None:
        """The model's own words; None if they say that something was or will be done.

        `problem`: why what the member asked for didn't happen.
        """
        now = self._now()
        system = en.ASSISTANT_ANSWER_PROMPT.format(
            today=now.strftime("%A, %d %B %Y"),
            guide=community.guide_for_prompt(db) or en.ASSISTANT_NO_GUIDE,
        )
        state = assistant_context.state(
            db,
            member,
            now=self._utcnow(),
            tz=ZoneInfo(self._s.timezone),
            weather=self._weather_reply(),
            contributions=self._my_contributions(db, member),
            direct=direct,
            parts=parts,
        )
        last = chat.message
        if problem:
            last += "\n\n" + en.ASSISTANT_NOT_DONE.format(problem=problem)
        prompt = [
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": en.ASSISTANT_STATE.format(now=f"{now:%A %d %B %Y, %H:%M}", state=state),
            },
            {"role": "assistant", "content": en.ASSISTANT_STATE_READ},
            *chat.turns(),
            {"role": "user", "content": last},
        ]
        try:
            answer = await self._llm.complete_text(prompt)
        except LLMError as e:
            log.warning("the model did not answer: %s", e)
            return problem or en.ASSISTANT_LLM_UNAVAILABLE
        answer = _WHERE_FROM.sub("", answer.removeprefix("COMMONS:")).strip()
        if claims_a_change(answer) or (
            not is_question(chat.text) and await self._sounds_done(answer)
        ):
            return None
        if invents(answer, "\n".join(t["content"] for t in prompt)):
            return problem or en.ASSISTANT_DOES_NOT_KNOW
        if len(answer) > MAX_REPLY_CHARS:
            answer = answer[:MAX_REPLY_CHARS].rstrip() + " …"
        return answer

    async def _sounds_done(self, answer: str) -> bool:
        """Whether a member would take this answer for a confirmation, asked of the model.

        `claims_a_change` knows the usual phrasings; this catches "you're in!".
        """
        prompt = [
            {"role": "system", "content": en.ASSISTANT_CHECK_PROMPT},
            {"role": "user", "content": en.ASSISTANT_CHECK_MESSAGE.format(answer=answer)},
        ]
        try:
            checked = await self._llm.complete_json(prompt, assistant_tools.YES_OR_NO)
        except LLMError:
            return False
        return checked.get("answer") == "yes"

    # --- without the model ---------------------------------------------------

    async def _without_model(
        self, db: Session, parts: list[ChatPart], key: tuple[str, str], turn: Turn
    ) -> str:
        """The model server is down: fixed phrasings still work."""
        intent = parse_rules(turn.chat.text)
        if intent is not None:
            return await self._act(db, turn.member, intent)
        for part in parts:
            outcome = part.without_model(db, turn)
            if outcome is not None:
                return self._answered(key, outcome)
        return en.ASSISTANT_LLM_UNAVAILABLE

    def _utcnow(self) -> datetime:
        return self._now().astimezone(UTC)

    # --- replies in code's words ---------------------------------------------

    async def _act(self, db: Session, member: Member, intent: Intent) -> str:
        if intent.name == "weather":
            return self._weather_reply()
        if intent.name in ("show_profile", "set_display_name") and intent.about_someone_else:
            return en.ASSISTANT_ONLY_YOURS
        if intent.name == "show_profile":
            return await self._show_profile(db, member)
        if intent.name == "my_contributions":
            if intent.about_someone_else:
                return en.ASSISTANT_ONLY_YOURS
            return self._my_contributions(db, member) or en.ASSISTANT_NOT_UNDERSTOOD
        if intent.name == "set_display_name":
            return await self._set_display_name(db, member, intent.display_name or "")
        return en.ASSISTANT_NOT_UNDERSTOOD

    def _weather_reply(self) -> str:
        """Tool: the forecast for the community's location. Code writes every number."""
        if self._weather is None or not self._weather.enabled:
            return en.WEATHER_NOT_CONFIGURED
        return describe(
            self._weather.forecast,
            self._s.weather_place,
            datetime.now(UTC),
            ZoneInfo(self._s.timezone),
        )

    def _my_contributions(self, db: Session, member: Member) -> str:
        """Tool: the sender's own contributions and badges (never anyone else's).

        Empty while no feature that is on answers it.
        """
        answers = features.parts(db, "my_contributions")
        if not answers:
            return ""
        text = answers[0](db, member, f"{self._s.public_url}/me")
        db.commit()
        return text

    async def _show_profile(self, db: Session, member: Member) -> str:
        # Matrix is the source of truth for the name; refresh COMMONS' copy.
        if self._names is not None:
            try:
                name = await self._names.get_display_name(member.matrix_user_id)
            except MatrixAdminError:
                pass
            else:
                if members.store_display_name(db, member, name):
                    db.commit()
        return en.ASSISTANT_PROFILE.format(
            name=member.display_name or en.ASSISTANT_NO_NAME,
            # The localpart, not the full id: Element turns "@name:server" into a mention.
            account=member.matrix_user_id.removeprefix("@").split(":", 1)[0],
            roles=", ".join(member.role_names),
        )

    async def _set_display_name(self, db: Session, member: Member, raw: str) -> str:
        """Tool: change the sender's own display name (and only theirs)."""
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
            AuthEvent(
                kind="display_name_changed", member_id=member.id, channel="matrix", ts=utcnow()
            )
        )
        db.commit()
        return en.ASSISTANT_NAME_CHANGED.format(name=name)
