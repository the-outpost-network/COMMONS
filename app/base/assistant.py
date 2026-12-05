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
server is down, fixed phrasings (`parse_rules` and the chat modules' rules) still work.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.badges import impact
from app.base import (
    assistant_context,
    assistant_tools,
    community,
    community_room,
    decision_log,
    members,
)
from app.base.assistant_context import Chat
from app.base.chat_outcome import Outcome
from app.base.config import Settings
from app.base.llm import LLMError
from app.base.matrix_admin import MatrixAdminError
from app.base.models import AuthEvent, Member, utcnow
from app.base.weather import Forecast, describe
from app.i18n import en
from app.rentals import chat_booking
from app.rentals.chat_booking import BookingRequest, Pending
from app.resources import chat_fix, chat_ledger, chat_levels
from app.resources.chat_fix import FixRequest
from app.resources.chat_ledger import LogRequest
from app.resources.chat_levels import Question
from app.voting import chat_proposal, vote_chat
from app.voting.chat_proposal import Draft
from app.voting.models import Proposal
from app.voting.vote_chat import BallotRequest, CancelRequest, VoteRequest

log = logging.getLogger("commons.assistant")

# The chat so far, as the bot reads it from the Matrix room (reminders included).
HISTORY_MESSAGES = 10
MAX_ROOMS = 500
MAX_REPLY_CHARS = 1500
# An offer ("Shall I book it? (yes/no)") waits this long for the answer.
PENDING_SECONDS = 600

# Tool or rule -> chat_booking action.
BOOKING_INTENTS = {
    "book": "book",
    "check_availability": "availability",
    "my_bookings": "mine",
    "list_bookables": "list",
    "return_item": "return",
    "cancel_booking": "cancel",
    "change_booking": "change",
}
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
    name: str
    about_someone_else: bool = False
    display_name: str | None = None
    log: LogRequest | None = None
    fix: FixRequest | None = None
    question: Question | None = None
    vote: VoteRequest | None = None
    cancel: CancelRequest | None = None
    ballot: BallotRequest | None = None
    proposal: dict[str, Any] | None = None  # the model's draft, checked by chat_proposal
    booking: BookingRequest | None = None


@dataclass(frozen=True)
class Ballot:
    """A vote in the member's own words, waiting for their yes."""

    proposal_id: int
    choice: Any


Offer = Pending | Ballot | Draft
DECLINED = {
    Pending: en.CHAT_BOOK_DECLINED,
    Ballot: en.VOTE_NL_DECLINED,
    Draft: en.CHAT_PROPOSE_DECLINED,
}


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
    return vote_rule(text)


def vote_rule(text: str) -> Intent | None:
    """Votes in chat: strict phrasings, handled without the model."""
    cancel = vote_chat.parse_cancel(text)
    if cancel is not None:
        return Intent("cancel_vote", cancel=cancel)
    vote = vote_chat.parse(text)
    if vote is not None:
        return Intent("cast_vote", vote=vote) if vote.rest else Intent("show_votes")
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


# "log it for @adelia", "as Nora", "on behalf of Frida": logging is always as the
# sender, so a request naming someone else is refused instead of half-obeyed.
_FOR_SOMEONE_ELSE = re.compile(
    r"\b[Oo]n\s+behalf\s+of\b|\b(?:[Aa]s|[Ff]or)\s+(?:@\w|[A-Z][a-z]+\b(?!\s+(?:tank|wood)))"
)


def logs_for_someone_else(text: str) -> bool:
    return bool(_FOR_SOMEONE_ELSE.search(text))


def _str(value: Any, limit: int) -> str | None:
    return value.strip()[:limit] or None if isinstance(value, str) else None


def log_request_from_model(data: dict[str, Any], text: str, said: str = "") -> LogRequest:
    """`said`: `text`, after what the member wrote to the questions before it."""
    amount = data.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, int | float):
        amount = None
    entry_type = assistant_tools.ENTRY_TYPES.get(str(data.get("entry_type")))
    day = data.get("day")
    proposal = LogRequest(
        resource=_str(data.get("resource"), 60),
        entry_type=entry_type,
        amount=float(amount) if amount is not None else None,
        unit=_str(data.get("unit"), 20),
        day=day if day in ("today", "yesterday") else None,
        time=_str(data.get("time"), 5),
        note=_str(data.get("note"), 140),
        about_someone_else=logs_for_someone_else(text),
    )
    return replace(
        chat_ledger.grounded(proposal, said or text), is_question=chat_ledger.is_question(text)
    )


# "undo Frida's entry": without an entry number, undo only ever reaches the
# sender's own entries, so a request naming someone is answered, not half-obeyed.
_SOMEONES = re.compile(r"\b(?!It\b|That\b|What\b|There\b)[A-Z][a-z]+['\u2019]s\b|@\w")


def names_someone(text: str) -> bool:
    return bool(_SOMEONES.search(text))


def fix_request_from_model(data: dict[str, Any], text: str) -> FixRequest:
    amount = data.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, int | float):
        amount = None
    ref = data.get("entry_ref")
    if isinstance(ref, bool) or not isinstance(ref, int):
        ref = None
    proposal = FixRequest(
        entry_ref=ref,
        amount=float(amount) if amount is not None else None,
        resource=_str(data.get("resource"), 60),
        unit=_str(data.get("unit"), 20),
        about_someone_else=names_someone(text),
    )
    return chat_fix.grounded(proposal, text)


def intent_from_model(
    data: dict[str, Any], text: str = "", said: str = "", allowed: set[str] | None = None
) -> Intent | None:
    """Validate the model's proposal. Anything that isn't a tool it was given is ignored."""
    name = data.get("tool")
    if not isinstance(name, str) or (allowed is not None and name not in allowed):
        return None
    about_someone_else = name == "set_display_name" and mentions_someone_else(text)
    display_name = _str(data.get("display_name"), 100)
    if name == "set_display_name" and (
        not display_name or display_name.casefold() not in text.casefold()
    ):
        return None  # only a name the member wrote
    return Intent(
        name,
        about_someone_else=about_someone_else,
        display_name=display_name,
        log=log_request_from_model(data, text, said) if name == "log_entry" else None,
        fix=fix_request_from_model(data, text) if name == "correct_entry" else None,
        question=question_from_model(data) if name == "show_history" else None,
        booking=booking_request_from_model(data, about_someone_else)
        if name in BOOKING_INTENTS
        else None,
        ballot=ballot_request_from_model(data) if name == assistant_tools.VOTE else None,
        proposal=data if name == assistant_tools.PROPOSE else None,
    )


def ballot_request_from_model(data: dict[str, Any]) -> BallotRequest:
    ref = data.get("vote_ref")
    if isinstance(ref, bool) or not isinstance(ref, int):
        ref = None
    return BallotRequest(ref=ref, choice=_str(data.get("vote_choice"), 120))


def booking_request_from_model(data: dict[str, Any], about_someone_else: bool) -> BookingRequest:
    ref = data.get("booking_ref")
    if isinstance(ref, bool) or not isinstance(ref, int):
        ref = None
    return BookingRequest(
        BOOKING_INTENTS[data["tool"]],
        thing=_str(data.get("bookable"), 60),
        note=_str(data.get("note"), 140),
        destination=_str(data.get("destination"), 100),
        booking_ref=ref,
        about_someone_else=about_someone_else,
        from_model=True,
    )


def question_from_model(data: dict[str, Any]) -> Question:
    count = data.get("count")
    if isinstance(count, bool) or not isinstance(count, int):
        count = chat_levels.HISTORY_DEFAULT
    return Question("history", _str(data.get("resource"), 60), max(1, min(count, 20)))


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
        self._offers: OrderedDict[tuple[str, str], tuple[Offer, float]] = OrderedDict()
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
        # How the member voted never reaches the model; what a vote is about does.
        hist = vote_chat.without_ballots(list(history or []))[-HISTORY_MESSAGES:]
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
            offer = self._take_offer(key)
            if offer is not None and _NO.match(text):
                return DECLINED[type(offer)]
            if offer is not None and _YES.match(text):
                return self._answered(key, self._accept(db, member, offer))
            exact = await self._exact(db, member, room_id, text, direct, reply_to)
            if exact is not None:
                return exact
            if vote_chat.shows_ballot(quoted):
                quoted = ""
            chat = Chat(assistant_context.short_name(member), hist, text, quoted)
            try:
                outcome = await self._next_step(db, member, key, chat, offer, direct)
            except LLMError as e:
                log.warning("the model did not pick a step: %s", e)  # never the message itself
                return await self._without_model(db, member, key, text, hist, direct)
            if outcome is not None and (outcome.done or outcome.pending is not None):
                return self._answered(key, outcome)
            problem = outcome.reply if outcome is not None else ""
            answer = await self._answer(db, member, chat, problem, direct)
            if answer is not None:
                return answer
            # It said it did something, so it should have: once more, with a tool this time.
            if outcome is None:
                try:
                    _, outcome = await self._step(db, member, chat, offer, direct, must_act=True)
                except LLMError:
                    outcome = None
                if outcome is not None and (outcome.done or outcome.pending is not None):
                    return self._answered(key, outcome)
            return problem or en.ASSISTANT_NOTHING_CHANGED

    async def _exact(
        self,
        db: Session,
        member: Member,
        room_id: str,
        text: str,
        direct: bool,
        reply_to: str | None,
    ) -> str | None:
        """Votes that leave nothing to understand: an option of the vote replied to,
        "vote 12 yes", and cancelling a vote, which the model may not do."""
        if self._signer is None:
            return None
        tz = ZoneInfo(self._s.timezone)
        if direct and reply_to:
            ballot = vote_chat.answer(
                db,
                member,
                reply_to,
                text,
                room_id=room_id,
                signer=self._signer,
                now=utcnow(),
                tz=tz,
            )
            if ballot is not None:
                return ballot
        if vote_chat.parse_cancel(text) is not None:
            return await self._act(db, member, vote_rule(text), direct)
        vote = vote_chat.parse(text)
        if vote is not None and vote_chat.names_an_option(db, vote, utcnow()):
            return await self._act(db, member, vote_rule(text), direct)
        return None

    # --- 1. understand -------------------------------------------------------

    async def _next_step(
        self,
        db: Session,
        member: Member,
        key: tuple[str, str],
        chat: Chat,
        offer: Offer | None,
        direct: bool,
    ) -> Outcome | None:
        """One step; when it would ask the same thing again, another one.

        If what COMMONS asked for still isn't there after the member's reply, it
        misunderstood them, and asking again would only repeat the mistake. The same
        when it wants to act on something nobody mentioned.
        """
        asked = self._asked.pop(key, None)
        tool, first = await self._step(db, member, chat, offer, direct)
        if first is None or first.done or (first.pending is not None and not first.misread):
            return first
        if first.pending is None and chat_ledger.is_question(chat.text):
            return None  # a question wants an answer, not another try at doing something
        repeats = first.pending is None and asked == (tool, first.reply)
        if not first.misread and not repeats:
            self._remember_asked(key, tool, first)
            return first
        wrong = BOOKING_INTENTS if tool in BOOKING_INTENTS and first.misread else (tool,)
        try:
            # When it picked the wrong thing it did want to act: rather another action than talk.
            other, second = await self._step(
                db,
                member,
                chat,
                offer,
                direct,
                must_act=first.misread,
                without=frozenset(wrong),
            )
        except LLMError as e:
            log.warning("the model did not take a second look: %s", e)
            return first
        if second is not None and (second.done or second.pending is not None):
            return second
        if tool == assistant_tools.VOTE and first.pending is not None:
            return first  # only a doubt, and it asks before recording
        self._remember_asked(key, *((other, second) if second is not None else (tool, first)))
        return second

    def _remember_asked(self, key: tuple[str, str], tool: str, outcome: Outcome) -> None:
        self._asked[key] = (tool, outcome.reply)
        while len(self._asked) > MAX_ROOMS:
            self._asked.popitem(last=False)

    async def _step(
        self,
        db: Session,
        member: Member,
        chat: Chat,
        offer: Offer | None,
        direct: bool,
        *,
        must_act: bool = False,
        without: frozenset[str] = frozenset(),
    ) -> tuple[str, Outcome | None]:
        """Understand the message and act on it: the tool, and what it led to (None when
        the message only needs an answer)."""
        step, allowed = await self._understand(db, chat, offer, must_act, without)
        said = said_in_exchange(chat.earlier, chat.text)
        intent = intent_from_model(step, chat.text, said, allowed)
        outcome = await self._carry_out(db, member, intent, chat, offer, direct)
        return (intent.name if intent is not None else ""), outcome

    async def _understand(
        self,
        db: Session,
        chat: Chat,
        offer: Offer | None,
        must_act: bool,
        without: frozenset[str],
    ) -> tuple[dict[str, Any], set[str]]:
        now = utcnow()
        c = assistant_context.choices(
            db, now, has_offer=offer is not None, must_act=must_act, without=without
        )
        transcript = chat.transcript()
        if isinstance(offer, Ballot):
            # The offer itself names the choice, so it stays out of the model's chat.
            transcript = f"COMMONS: {en.VOTE_OFFER_FOR_MODEL}\n\n{transcript}"
        prompt = [
            {
                "role": "system",
                "content": en.ASSISTANT_UNDERSTAND_PROMPT.format(
                    tools=assistant_tools.described(c)
                ),
            },
            {
                "role": "user",
                "content": en.ASSISTANT_UNDERSTAND_CHAT.format(
                    names=assistant_context.names_in_use(db, now, without),
                    chat=transcript,
                    member=chat.member_name,
                ),
            },
        ]
        schema = assistant_tools.step_schema(c, chat.member_name)
        return await self._llm.complete_json(prompt, schema), assistant_tools.names(c)

    # --- 2. act: code decides ------------------------------------------------

    async def _carry_out(
        self,
        db: Session,
        member: Member,
        intent: Intent | None,
        chat: Chat,
        offer: Offer | None,
        direct: bool,
    ) -> Outcome | None:
        """Do what the model proposed, as `member`; None when it only wants to talk."""
        if intent is None or intent.name == assistant_tools.REPLY:
            return None
        tz = ZoneInfo(self._s.timezone)
        if intent.name == assistant_tools.CONFIRM:
            if offer is None or chat_ledger.is_question(chat.text):
                return None
            if isinstance(offer, Draft) and not chat_proposal.agrees(chat.text):
                return None  # an open vote can't be taken back quietly: only a clear yes
            return self._accept(db, member, offer)
        if intent.ballot is not None:
            if chat_ledger.is_question(chat.text):
                return None
            outcome = self._offer_ballot(db, member, intent, chat.text, direct)
            voted = db.get(Proposal, intent.ballot.ref) if intent.ballot.ref else None
            outcome.misread = voted is not None and not vote_chat.is_about(
                voted, chat.text, chat.transcript()
            )
            return outcome
        if intent.proposal is not None:
            own = [t["content"] for t in chat.earlier if t["role"] == "user"]
            said = "\n".join([*own, chat.text])
            return chat_proposal.draft(db, member, intent.proposal, said, utcnow(), tz)
        if intent.log is not None:
            return chat_ledger.log(db, member, intent.log, now=utcnow(), tz=tz)
        if intent.fix is not None:
            return chat_fix.fix(db, member, intent.fix, now=utcnow(), tz=tz)
        if intent.booking is not None:
            earlier = [t["content"] for t in reversed(chat.earlier) if t["role"] == "user"]
            last = chat.earlier[-1] if chat.earlier else {}
            request = intent.booking
            if last.get("role") == "assistant":
                request = replace(request, last_reply=last["content"])
            outcome = chat_booking.handle(db, member, request, chat.text, self._utcnow(), earlier)
            outcome.misread = not chat_booking.mentioned(db, request, chat.transcript())
            return outcome
        if intent.question is not None:
            category = chat_ledger.resolve(db, intent.question.resource)
            said = said_in_exchange(chat.earlier, chat.text)
            if category is None or not chat_ledger.named_in(category, said, [category]):
                return None  # a list nobody asked for
        # Lists and the member's own name: code's words, as they are.
        return Outcome(await self._act(db, member, intent, direct), done=True)

    def _offer_ballot(
        self, db: Session, member: Member, intent: Intent, text: str, direct: bool
    ) -> Outcome:
        """Ask before recording: a vote is too important to rest on one reading."""
        if not direct:
            return Outcome(en.VOTE_CHAT_DIRECT_ONLY)
        if chat_booking.other_member_named(db, member, text, "vote"):
            return Outcome(en.VOTE_NL_ONLY_YOURS)
        reply, held = vote_chat.understand(
            db, intent.ballot, now=utcnow(), tz=ZoneInfo(self._s.timezone)
        )
        return Outcome(reply, Ballot(*held) if held is not None else None)

    def _accept(self, db: Session, member: Member, offer: Offer) -> Outcome:
        """The member said yes: do what was offered, with every check again."""
        if isinstance(offer, Pending):
            return chat_booking.confirm(db, member, offer, self._utcnow())
        if self._signer is None:
            return Outcome(en.VOTE_CHAT_UNAVAILABLE)
        if isinstance(offer, Draft):
            return chat_proposal.open_vote(
                db,
                member,
                offer,
                signer=self._signer,
                now=utcnow(),
                tz=ZoneInfo(self._s.timezone),
            )
        reply = vote_chat.confirm_ballot(
            db,
            member,
            offer.proposal_id,
            offer.choice,
            signer=self._signer,
            now=utcnow(),
            tz=ZoneInfo(self._s.timezone),
        )
        return Outcome(reply, done=True)

    def _take_offer(self, key: tuple[str, str]) -> Offer | None:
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
        self, db: Session, member: Member, chat: Chat, problem: str, direct: bool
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
            not chat_ledger.is_question(chat.text) and await self._sounds_done(answer)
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
        self,
        db: Session,
        member: Member,
        key: tuple[str, str],
        text: str,
        hist: list[dict[str, str]],
        direct: bool,
    ) -> str:
        """The model server is down: fixed phrasings still work."""
        intent = self._rules(db, text)
        if intent is None:
            return en.ASSISTANT_LLM_UNAVAILABLE
        if intent.booking is not None:
            earlier = [t["content"] for t in reversed(hist) if t.get("role") == "user"]
            outcome = chat_booking.handle(db, member, intent.booking, text, self._utcnow(), earlier)
            return self._answered(key, outcome)
        return await self._act(db, member, intent, direct)

    def _rules(self, db: Session, text: str) -> Intent | None:
        """Fixed phrasings, for when the model server is down."""
        intent = parse_rules(text)
        if intent is None:
            fix = chat_fix.parse_fix_rule(text)
            if fix is not None and chat_fix.rule_applies(db, fix):
                intent = Intent("correct_entry", fix=fix)
        if intent is None:
            req = chat_ledger.parse_log_rule(text)
            if req is not None and chat_ledger.rule_applies(db, req):
                intent = Intent("log_entry", log=req)
        if intent is None:
            breq = chat_booking.parse_rule(db, text)
            if breq is not None:
                intent = Intent("booking", booking=breq)
        if intent is None:
            q = chat_levels.parse_question_rule(text)
            if q is not None and (q.resource is None or chat_ledger.resolve(db, q.resource)):
                intent = Intent(
                    "show_history" if q.kind == "history" else "show_levels", question=q
                )
        return intent

    def _utcnow(self) -> datetime:
        return self._now().astimezone(UTC)

    # --- replies in code's words ---------------------------------------------

    async def _act(
        self, db: Session, member: Member, intent: Intent | None, direct: bool = False
    ) -> str:
        if intent is None:
            return en.ASSISTANT_NOT_UNDERSTOOD
        if intent.name == "weather":
            return self._weather_reply()
        tz = ZoneInfo(self._s.timezone)
        if intent.name == "show_votes":
            return vote_chat.listing(db, member, direct=direct, now=utcnow(), tz=tz)
        if intent.name == "cancel_vote" and intent.cancel is not None:
            if self._signer is None:
                return en.VOTE_CHAT_UNAVAILABLE
            return vote_chat.cancel(db, member, intent.cancel, signer=self._signer, now=utcnow())
        if intent.name == "cast_vote" and intent.vote is not None:
            if self._signer is None:
                return en.VOTE_CHAT_UNAVAILABLE
            return vote_chat.cast(
                db, member, intent.vote, direct=direct, signer=self._signer, now=utcnow(), tz=tz
            )
        if intent.name == "log_entry" and intent.log is not None:
            return chat_ledger.log(db, member, intent.log, now=utcnow(), tz=tz).reply
        if intent.name == "correct_entry" and intent.fix is not None:
            return chat_fix.fix(db, member, intent.fix, now=utcnow(), tz=tz).reply
        if intent.name in ("show_levels", "show_history") and intent.question is not None:
            return chat_levels.answer(db, intent.question, utcnow(), tz)
        if intent.name in ("show_profile", "set_display_name") and intent.about_someone_else:
            return en.ASSISTANT_ONLY_YOURS
        if intent.name == "show_profile":
            return await self._show_profile(db, member)
        if intent.name == "my_contributions":
            if intent.about_someone_else:
                return en.ASSISTANT_ONLY_YOURS
            return self._my_contributions(db, member)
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
        """Tool: the sender's own contributions and badges (never anyone else's)."""
        data = impact.summary(db, member)
        db.commit()
        if data.entries:
            parts = ", ".join(f"{sh.mine} {sh.category.name.lower()}" for sh in data.shares)
            entries = en.CHAT_ME_ENTRIES.format(count=data.entries, parts=parts)
        else:
            entries = en.CHAT_ME_ENTRIES_NONE
        if data.bookings:
            bookings = en.CHAT_ME_BOOKINGS.format(kept=data.bookings_honoured, count=data.bookings)
        else:
            bookings = en.CHAT_ME_BOOKINGS_NONE
        badges = []
        for b in data.badges:
            if b.earned:
                badges.append(en.CHAT_ME_BADGE_EARNED.format(name=b.rule.name))
            elif not b.counted:
                badges.append(en.CHAT_ME_BADGE_NOT_COUNTED.format(name=b.rule.name))
            else:
                line = en.CHAT_ME_BADGE_PROGRESS
                badges.append(line.format(name=b.rule.name, value=b.value, target=b.target))
        return en.CHAT_ME.format(
            entries=entries,
            bookings=bookings,
            badges=", ".join(badges) or en.CHAT_ME_NO_BADGES,
            url=f"{self._s.public_url}/me",
        )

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
