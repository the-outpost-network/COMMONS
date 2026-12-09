"""Votes in chat: the vote tools (app/voting/chat.py) and the bot's vote messages.

A ballot is accepted only in a direct chat with the bot, because in a group room the
message itself would reveal the choice. Voting goes through `governance.cast_vote`,
exactly like the web, with channel `matrix`.

Vote messages are notifications, one per member, queued by governance in the same
transaction as the change (app/notifications/outbox.py). The bot fetches them over
the internal API and confirms delivery, so a restart of the bot loses none. Code
writes every fact in a message. The local model adds one checked, neutral opening
sentence, the same for everyone who gets that message.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import community_room, decision_log
from app.base.models import DecisionLog, User
from app.i18n import en
from app.notifications import feed, outbox
from app.notifications.models import Notification
from app.notifications.outbox import DROP, WAIT, Block, Bold, render
from app.voting import governance
from app.voting.models import Proposal, Vote
from app.voting.proposals import amount_text

log = logging.getLogger("commons.vote_chat")

MAX_LISTED = 10
RECENT = timedelta(days=14)
MAX_RECENT = 3
KEYCAPS = tuple(f"{n}\ufe0f\u20e3" for n in range(1, 7))  # 1️⃣ .. 6️⃣
ABSTAIN_KEY = "\U0001f937"  # 🤷

MAX_INTROS = 3  # per request from the bot; CPU inference is slow
INTRO_TIMEOUT = 75.0  # the first answer after a pause took about a minute on the box
INTRO_BUDGET = 45.0  # no further intro is started after this long
INTRO_MIN = 12
INTRO_MAX = 120
INTRO_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"intro": {"type": "string", "maxLength": INTRO_MAX}},
    "required": ["intro"],
    "additionalProperties": False,
}
REASON_MIN = 6
REASON_MAX = 200
REASON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"reason": {"type": "string", "maxLength": REASON_MAX}},
    "required": ["reason"],
    "additionalProperties": False,
}
_REASON_BANNED = re.compile(r"[@#<>\[\]`*_|{}\\]|https?|www\.|://", re.IGNORECASE)
_NEGATION = re.compile(r"\b(?:not|no|never|none|cannot)\b|n['\u2019]t\b", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[.!?]")
_INTRO_BANNED = re.compile(
    r"[\d@#<>\[\]`*_|{}\\/:]|https?|www\."
    r"|\b(?:passed|rejected|approved|denied|won|lost|tie|yes|no|abstain|should|must|recommend"
    r"|best|better|worse|excit\w*|thrill\w*|support|oppose|against|favou?r|ignore|instructions?)\b",
    re.IGNORECASE,
)

_BALLOT_STARTS = (en.VOTE_CHAT_RECORDED.split("{", 1)[0],)


def shows_ballot(text: str) -> bool:
    """A message of COMMONS that says how the member voted or is about to vote."""
    return text.startswith(_BALLOT_STARTS)


def without_ballots(history: list[dict[str, str]]) -> list[dict[str, str]]:
    """The chat for the model, minus recorded ballots and the messages that cast them.

    How a member voted is secret, also from the model. What a vote is about is
    not: the vote messages stay, so "what kind of van?" after a vote about buying
    a van can be answered from that message.
    """
    hidden = set()
    for i, turn in enumerate(history):
        if turn.get("role") == "assistant" and shows_ballot(turn.get("content", "")):
            hidden.add(i)
            if i and history[i - 1].get("role") == "user":
                hidden.add(i - 1)
    return [t for i, t in enumerate(history) if i not in hidden]


def open_votes(db: Session, now: datetime) -> list[Proposal]:
    return list(
        db.scalars(
            select(Proposal)
            .where(Proposal.status == "open", Proposal.closes_at > now)
            .order_by(Proposal.closes_at, Proposal.id)
        )
    )


def when_text(ts: datetime, tz: ZoneInfo) -> str:
    local = ts.astimezone(tz)
    return f"{local:%a} {local.day} {local:%b} {local:%H:%M}"


def _card(p: Proposal, tz: ZoneInfo) -> list[str]:
    """Question, context, numbered options and closing time. Member text is plain text."""
    lines = [en.VOTE_CHAT_TITLE.format(id=p.id, question=p.question)]
    if p.why:
        lines.append(p.why)
    if (amount := amount_text(p)) is not None:
        lines.append(en.VOTE_CHAT_AMOUNT.format(amount=amount))
    lines += [f"{KEYCAPS[i]} {o.label}" for i, o in enumerate(p.options)]
    lines.append(en.VOTE_CHAT_CLOSES.format(when=when_text(p.closes_at, tz)))
    return lines


def recent_votes(db: Session, now: datetime) -> list[Proposal]:
    """Votes that ended lately, newest first: members still talk about them."""
    return list(
        db.scalars(
            select(Proposal)
            .where(Proposal.status != "open", Proposal.ended_at > now - RECENT)
            .order_by(Proposal.ended_at.desc(), Proposal.id.desc())
            .limit(MAX_RECENT)
        )
    )


def for_model(p: Proposal, tz: ZoneInfo) -> str:
    """One vote in one line, the same for everyone: nothing about who voted or how."""
    parts = [en.VOTE_CHAT_TITLE.format(id=p.id, question=p.question)]
    if p.why:
        parts.append(en.VOTE_MSG_WHY.format(why=p.why))
    if (amount := amount_text(p)) is not None:
        parts.append(en.VOTE_CHAT_AMOUNT.format(amount=amount))
    parts.append(en.VOTE_STATE_PROPOSER.format(name=_proposer(p)))
    parts.append(en.VOTE_ROOM_OPTIONS.format(options=" / ".join(o.label for o in p.options)))
    if p.status == "open":
        parts.append(en.VOTE_CHAT_CLOSES.format(when=when_text(p.closes_at, tz)))
    elif p.status == "cancelled":
        parts.append(en.VOTE_STATE_CANCELLED)
    elif p.outcome == "decided":
        parts.append(en.VOTE_STATE_DECIDED.format(choice=_label(p, p.outcome_option_id)))
    else:
        parts.append(en.VOTE_STATE_UNDECIDED)
    return "- " + " | ".join(" ".join(part.split()) for part in parts)


def _label(p: Proposal, option_id: int | None) -> str:
    return governance.label_of(p, option_id) or en.VOTES_ABSTAIN


def listing(db: Session, member: User, *, direct: bool, now: datetime, tz: ZoneInfo) -> str:
    votes = open_votes(db, now)
    if not votes:
        return en.VOTE_CHAT_NONE
    blocks = []
    for p in votes[:MAX_LISTED]:
        lines = _card(p, tz)
        if direct:  # your own choice is shown to you, never in a shared room
            mine = governance.current_vote(db, p, member)
            lines.append(
                en.VOTE_CHAT_NOT_VOTED
                if mine is None
                else en.VOTE_CHAT_YOURS.format(choice=_label(p, mine.option_id))
            )
        blocks.append("\n".join(lines))
    footer = en.VOTE_CHAT_HOW if direct else en.VOTE_CHAT_DIRECT_ONLY
    return "\n\n".join([*blocks, footer])


def is_named(p: Proposal, words: str) -> bool:
    """Whether `words` name this vote: its number, or words of its question."""
    folded = words.casefold()
    if re.search(rf"#?\b{p.id}\b", folded):
        return True
    question = p.question.casefold()
    return folded.strip() in question or any(
        w in question for w in re.findall(r"[^\W\d_]{4,}", folded)
    )


def _choice(p: Proposal, raw: str) -> governance.Choice | None:
    raw = raw.strip().strip("\"'\u201c\u201d").strip().casefold()
    if raw == governance.ABSTAIN:
        return governance.ABSTAIN
    if raw.isdecimal():
        position = int(raw)
        return p.options[position - 1].id if 1 <= position <= len(p.options) else None
    return next((o.id for o in p.options if o.label.casefold() == raw), None)


def cast(
    db: Session,
    member: User,
    vote_number: int,
    choice: str,
    *,
    signer: decision_log.Signer,
    now: datetime,
    tz: ZoneInfo,
) -> str:
    """Record `member`'s vote. Nothing is written unless the vote and option exist."""
    p = next((v for v in open_votes(db, now) if v.id == vote_number), None)
    if p is None:
        return en.VOTE_CHAT_NOT_OPEN.format(id=vote_number)
    picked = _choice(p, choice)
    if picked is None:
        return "\n\n".join([en.VOTE_CHAT_NO_OPTION, "\n".join(_card(p, tz))])
    return _record(db, member, p, picked, signer, now, tz)


def _record(
    db: Session,
    member: User,
    p: Proposal,
    choice: governance.Choice,
    signer: decision_log.Signer,
    now: datetime,
    tz: ZoneInfo,
) -> str:
    question = p.question
    label = _label(p, None if choice == governance.ABSTAIN else choice)
    closes = when_text(p.closes_at, tz)
    try:
        governance.cast_vote(db, member, p.id, choice, signer=signer, channel="matrix", now=now)
        db.commit()
    except governance.GovernanceError as e:
        db.rollback()
        return en.VOTE_CHAT_REFUSED.format(reason=e)
    db.refresh(p)
    if p.status != "open":
        return en.VOTE_CHAT_RECORDED_LAST.format(choice=label, question=question)
    return en.VOTE_CHAT_RECORDED.format(choice=label, question=question, when=closes)


def cancel(
    db: Session,
    member: User,
    vote_number: int,
    reason: str,
    *,
    signer: decision_log.Signer,
    now: datetime,
) -> str:
    """Cancel a vote as `member` (board or admin), with the reason they gave."""
    if not governance.can_govern(member):
        return en.VOTE_CHAT_CANCEL_NOT_ALLOWED
    reason = " ".join(reason.split())
    if not reason:
        return en.VOTE_CHAT_CANCEL_NO_REASON
    p = db.get(Proposal, vote_number)
    if p is None:
        return en.VOTE_CHAT_CANCEL_UNKNOWN.format(id=vote_number)
    question = p.question
    try:
        governance.cancel_proposal(
            db, member, p.id, reason, signer=signer, channel="matrix", now=now
        )
        db.commit()
    except governance.NotAllowed:
        db.rollback()
        return en.VOTE_CHAT_CANCEL_NOT_ALLOWED
    except governance.GovernanceError as e:
        db.rollback()
        return en.VOTE_CHAT_REFUSED.format(reason=e)
    return en.VOTE_CHAT_CANCEL_DONE.format(id=vote_number, question=question, reason=reason)


# --- vote messages from the bot ------------------------------------------------


def _proposer(p: Proposal) -> str:
    if p.anonymous:
        return en.VOTES_ANONYMOUS
    return p.creator.display_name or p.creator.matrix_user_id.removeprefix("@").split(":", 1)[0]


KINDS = ("vote.opened", "vote.reminder", "vote.closed", "vote.cancelled")
TAPPABLE = ("vote.opened", "vote.reminder")


def _short(n: Notification) -> str:
    """ "vote.opened" -> "opened", as the texts are keyed."""
    return n.kind.removeprefix("vote.")


def _intro(n: Notification) -> str:
    return n.details.get("intro") or en.VOTE_MSG_INTRO[_short(n)]


def _invitation(db: Session, n: Notification, p: Proposal, tz: ZoneInfo) -> list[Block]:
    head = (
        en.VOTE_MSG_OPENED.format(id=p.id)
        if n.kind == "vote.opened"
        else en.VOTE_MSG_REMINDER.format(id=p.id, time=f"{p.closes_at.astimezone(tz):%H:%M}")
    )
    top: Block = [head, Bold(p.question), _intro(n)]
    if n.kind == "vote.reminder":
        top.append(en.VOTE_CHAT_NOT_VOTED)
    amount = amount_text(p)
    type_name = governance.type_names(db).get(p.vote_type, p.vote_type)
    details: Block = [
        en.VOTE_MSG_WHY.format(why=p.why) if p.why else "",
        en.VOTE_CHAT_AMOUNT.format(amount=amount) if amount is not None else "",
        en.VOTE_MSG_BY.format(name=_proposer(p), type=type_name),
    ]
    options: Block = [
        Bold(en.VOTE_MSG_OPTIONS),
        *(f"{KEYCAPS[i]} {o.label}" for i, o in enumerate(p.options)),
    ]
    closes: Block = [en.VOTE_CHAT_CLOSES.format(when=when_text(p.closes_at, tz))]
    how = en.VOTE_CHAT_TAP.format(last=KEYCAPS[len(p.options) - 1], abstain=ABSTAIN_KEY)
    return [top, details, options, closes, [how]]


def _result(db: Session, p: Proposal, intro: str) -> list[Block]:
    """The result as signed in the decision log."""
    entry = db.scalar(
        select(DecisionLog).where(
            DecisionLog.kind == "proposal.closed",
            DecisionLog.payload_json["proposal_id"].as_integer() == p.id,
        )
    )
    data: dict[str, Any] = entry.payload_json if entry is not None else {}
    passed = p.outcome == "decided"
    outcome = (
        en.VOTE_CHAT_PASSED.format(option=data.get("outcome_label"))
        if passed
        else en.VOTE_CHAT_REJECTED.get(p.outcome or "", en.VOTE_CHAT_REJECTED["no_votes"])
    )
    head = en.VOTE_MSG_PASSED if passed else en.VOTE_MSG_REJECTED
    counts: Block = [f"{row['label']}: {row['votes']}" for row in data.get("tally", [])]
    if entry is not None:
        counts.append(
            en.VOTE_CHAT_COUNTS.format(
                abstained=data["abstained"],
                turnout=data["turnout"],
                eligible=data["eligible"],
                seq=entry.seq,
            )
        )
    return [[head.format(id=p.id), Bold(p.question), intro], [Bold(outcome)], counts]


def _message(db: Session, n: Notification, p: Proposal, tz: ZoneInfo) -> tuple[str, str]:
    if n.kind == "vote.closed":
        return render(_result(db, p, _intro(n)))
    if n.kind == "vote.cancelled":
        reworded = n.details.get("reworded_reason")
        return render(
            [
                [en.VOTE_MSG_CANCELLED.format(id=p.id), Bold(p.question), _intro(n)],
                [
                    en.VOTE_MSG_REASON.format(reason=reworded or p.cancel_reason),
                    en.VOTE_MSG_REWORDED if reworded else "",
                ],
            ]
        )
    return render(_invitation(db, n, p, tz))


def _has_voted(db: Session, p: Proposal, user_id: int) -> bool:
    return (
        db.scalar(
            select(Vote.id).where(
                Vote.proposal_id == p.id, Vote.user_id == user_id, Vote.superseded_at.is_(None)
            )
        )
        is not None
    )


def _reminders_allowed(db: Session, now: datetime, tz: ZoneInfo) -> bool:
    """Reminders wait outside the configured hours, however late they were queued."""
    try:
        rules = governance.voting_rules(db)
    except governance.GovernanceError:
        return False
    return governance.in_reminder_window(rules, now, tz)


def _newer_reminder(db: Session, n: Notification) -> bool:
    """If the bot was away, only the latest reminder of a vote is still worth sending."""
    return (
        db.scalar(
            select(Notification.id).where(
                Notification.kind == "vote.reminder",
                Notification.user_id == n.user_id,
                Notification.subject_kind == "proposal",
                Notification.subject_id == n.subject_id,
                Notification.id > n.id,
            )
        )
        is not None
    )


def _still_to_say(db: Session, n: Notification, now: datetime) -> Proposal | None:
    """The vote, unless this message has nothing left to say."""
    p = db.get(Proposal, n.subject_id)
    if p is None:
        return None
    if n.kind in TAPPABLE and (p.status != "open" or p.closes_at <= now):
        return None
    if n.kind == "vote.reminder" and (_newer_reminder(db, n) or _has_voted(db, p, n.user_id)):
        return None
    return p


def vote_message(
    db: Session, n: Notification, now: datetime, tz: ZoneInfo
) -> dict[str, Any] | None:
    """A vote message for one member: written now; it waits for its opening line."""
    p = _still_to_say(db, n, now)
    if p is None:
        return DROP
    if n.kind == "vote.reminder" and not _reminders_allowed(db, now, tz):
        return WAIT
    if "intro" not in n.details:
        return WAIT
    text, html = _message(db, n, p, tz)
    return {
        "text": text,
        "html": html,
        "proposal_id": p.id,
        # Pre-react with these, and report the message so taps can be mapped.
        "keys": tap_keys(p) if n.kind in TAPPABLE else [],
    }


MESSAGES = dict.fromkeys(KINDS, vote_message)


def clean_intro(raw: Any, labels: Iterable[str] = ()) -> str:
    """The model's line if it is one short neutral sentence, otherwise ''.

    It goes to every member, and the question it is based on is member text, so
    anything that could carry a link, a mention, a fact or a recommendation is refused.
    """
    if not isinstance(raw, str):
        return ""
    line = raw.strip()
    if not INTRO_MIN <= len(line) <= INTRO_MAX or "\n" in line or _INTRO_BANNED.search(line):
        return ""
    if len(_SENTENCE_END.findall(line)) != 1 or line[-1] not in ".!":
        return ""
    folded = line.casefold()
    if any(len(label) >= 3 and label.casefold() in folded for label in labels):
        return ""
    return line


def _word_starts(text: str) -> set[str]:
    return {w[:4].casefold() for w in re.findall(r"[^\W\d_]{3,}", text)}


def clean_reason(raw: Any, original: str) -> str:
    """The model's wording if it can't have changed what the member said, otherwise ''."""
    if not isinstance(raw, str):
        return ""
    line = raw.strip()
    if not REASON_MIN <= len(line) <= REASON_MAX or "\n" in line or _REASON_BANNED.search(line):
        return ""
    if len(_SENTENCE_END.findall(line)) > 2:
        return ""
    if not set(re.findall(r"\d+", line)) <= set(re.findall(r"\d+", original)):
        return ""  # a number the member didn't give
    if bool(_NEGATION.search(line)) != bool(_NEGATION.search(original)):
        return ""  # the meaning may have flipped
    words = _word_starts(original)
    return line if not words or words & _word_starts(line) else ""


async def _ask_reason(llm: Any, reason: str) -> str:
    messages = [
        {"role": "system", "content": en.VOTE_REASON_SYSTEM},
        {"role": "user", "content": en.VOTE_REASON_USER.format(reason=reason)},
    ]
    try:
        data = await asyncio.wait_for(llm.complete_json(messages, REASON_SCHEMA), INTRO_TIMEOUT)
    except Exception as e:  # the message then shows the member's own words
        log.info("no reworded reason from the model: %s", type(e).__name__)
        return ""
    return clean_reason(data.get("reason"), reason)


async def _ask_intro(llm: Any, kind: str, question: str, labels: list[str]) -> str:
    messages = [
        {"role": "system", "content": en.VOTE_INTRO_SYSTEM},
        {
            "role": "user",
            "content": en.VOTE_INTRO_USER.format(
                event=en.VOTE_INTRO_EVENT[kind], question=question
            ),
        },
    ]
    try:
        data = await asyncio.wait_for(llm.complete_json(messages, INTRO_SCHEMA), INTRO_TIMEOUT)
    except Exception as e:  # the message goes out with the fixed line instead
        log.info("no vote message intro from the model: %s", type(e).__name__)
        return ""
    return clean_intro(data.get("intro"), labels)


def _waiting_for_intro(db: Session, now: datetime) -> list[Notification]:
    return [
        n
        for n in outbox.due(db, now)
        if n.kind in KINDS and "intro" not in n.details and _still_to_say(db, n, now)
    ]


def _same_message(n: Notification) -> tuple[str, int | None, Any]:
    return (n.kind, n.subject_id, n.details.get("minute"))


async def write_intros(db: Session, llm: Any, now: datetime, tz: ZoneInfo) -> None:
    """Let the model write the opening line of waiting messages, a few per call.

    One line per message, the same for every member who gets it.
    """
    groups: dict[tuple, tuple[str, str, list[str], str | None]] = {}
    for n in _waiting_for_intro(db, now):
        key = _same_message(n)
        if key not in groups and len(groups) < MAX_INTROS:
            p = db.get(Proposal, n.subject_id)
            groups[key] = (_short(n), p.question, [o.label for o in p.options], p.cancel_reason)
    db.rollback()  # no open transaction while the model is thinking
    started = time.monotonic()
    for key, (kind, question, labels, reason) in groups.items():
        if time.monotonic() - started > INTRO_BUDGET:
            break  # the rest follow on the bot's next request
        written = {"intro": await _ask_intro(llm, kind, question, labels)}
        if kind == "cancelled" and reason:
            reworded = await _ask_reason(llm, reason)
            if reworded:
                written["reworded_reason"] = reworded
        for n in _waiting_for_intro(db, now):
            if _same_message(n) == key:
                n.details = {**n.details, **written}
        db.commit()


# --- the COMMONS room and taps in direct chats -------------------------------------


def tap_keys(p: Proposal) -> list[str]:
    return [*KEYCAPS[: len(p.options)], ABSTAIN_KEY]


def announcement(db: Session, p: Proposal, tz: ZoneInfo) -> tuple[str, str]:
    """The room post for a new vote. It never takes ballots: those stay in direct chats."""
    amount = amount_text(p)
    type_name = governance.type_names(db).get(p.vote_type, p.vote_type)
    return render(
        [
            [en.VOTE_ROOM_HEAD.format(id=p.id), Bold(p.question)],
            [
                en.VOTE_MSG_WHY.format(why=p.why) if p.why else "",
                en.VOTE_CHAT_AMOUNT.format(amount=amount) if amount is not None else "",
                en.VOTE_MSG_BY.format(name=_proposer(p), type=type_name),
            ],
            [en.VOTE_ROOM_OPTIONS.format(options=" \u00b7 ".join(o.label for o in p.options))],
            [en.VOTE_CHAT_CLOSES.format(when=when_text(p.closes_at, tz))],
            [en.VOTE_ROOM_HOW],
        ]
    )


def room_result(db: Session, p: Proposal) -> tuple[str, str]:
    if p.status == "cancelled":
        return render(
            [
                [en.VOTE_MSG_CANCELLED.format(id=p.id), Bold(p.question)],
                [en.VOTE_MSG_REASON.format(reason=p.cancel_reason)],
            ]
        )
    blocks = _result(db, p, "")
    blocks[0] = [b for b in blocks[0] if b]
    return render(blocks)


def announced(db: Session, proposal_id: int) -> Notification | None:
    """The room line that announced the vote, once the bot has said where it is."""
    return feed.latest(db, "proposal.opened", ("proposal", proposal_id))


def remember_message(
    db: Session,
    proposal_id: int,
    kind: str,
    room_id: str,
    event_id: str,
    user_id: str | None,
    now: datetime,
) -> bool:
    """Store which chat message shows which vote (and, in a direct chat, to whom)."""
    if db.get(Proposal, proposal_id) is None:
        return False
    if db.scalar(select(Notification.id).where(Notification.chat_message_id == event_id)):
        return True  # told twice
    if kind == "room":
        n = announced(db, proposal_id)
    else:
        member = db.scalar(select(User).where(User.matrix_user_id == user_id))
        if member is None:
            return False
        n = db.scalar(
            select(Notification)
            .where(
                Notification.kind.in_(TAPPABLE),
                Notification.user_id == member.id,
                Notification.subject_kind == "proposal",
                Notification.subject_id == proposal_id,
                Notification.chat_message_id.is_(None),
            )
            .order_by(Notification.id.desc())
            .limit(1)
        )
    if n is None:
        return False
    n.chat_message_id = event_id
    n.details = {**n.details, "room_id": room_id}
    return True


def is_vote_message(db: Session, event_id: str) -> bool:
    """A direct vote message: the only messages whose taps can be ballots."""
    return (
        db.scalar(
            select(Notification.id).where(
                Notification.chat_message_id == event_id,
                Notification.kind.in_(TAPPABLE),
                Notification.user_id.is_not(None),
            )
        )
        is not None
    )


def _choice_for_key(p: Proposal, key: str) -> governance.Choice | None:
    key = key.replace("\ufe0f", "")
    if key == ABSTAIN_KEY:
        return governance.ABSTAIN
    caps = [k.replace("\ufe0f", "") for k in KEYCAPS]
    if key in caps and caps.index(key) < len(p.options):
        return p.options[caps.index(key)].id
    return None


def tap(
    db: Session,
    member: User,
    event_id: str,
    key: str,
    *,
    room_id: str,
    signer: decision_log.Signer,
    now: datetime,
    tz: ZoneInfo,
) -> str | None:
    """A reaction on a vote message in `member`'s own direct chat; None = not a ballot."""
    if community_room.is_shared_room(db, room_id):
        return None
    message = db.scalar(
        select(Notification).where(
            Notification.chat_message_id == event_id,
            Notification.kind.in_(TAPPABLE),
            Notification.user_id == member.id,
        )
    )
    if message is None or message.details.get("room_id") != room_id:
        return None
    p = db.get(Proposal, message.subject_id)
    choice = _choice_for_key(p, key) if p is not None else None
    if p is None or choice is None:
        return None
    return _record(db, member, p, choice, signer, now, tz)
