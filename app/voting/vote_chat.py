"""Votes in chat: the vote tools (app/voting/chat.py) and the bot's vote messages.

A vote is accepted only in a direct chat with the bot, because in a group room the
message itself would reveal the choice. Voting goes through `governance.cast_vote`,
exactly like the web, with channel `matrix`. Taps count only on open votes: the chat
server keeps reactions unencrypted, so a tap on a secret vote would show the choice.
A secret vote is answered in words, in the encrypted direct chat, or on the web.

Vote messages are notifications, one per member, queued by governance in the same
transaction as the change (app/notifications/outbox.py). The bot fetches them over
the internal API and confirms delivery, so a restart of the bot loses none. Code
gives the facts, from the vote and the signed decision log; COMMONS' agent writes
each message in its own words (app/notifications/outbox.py).
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.base import community_room, decision_log, features
from app.base.audit import decision_of
from app.base.models import DecisionLog, User
from app.i18n import en
from app.notifications import feed
from app.notifications.models import Notification
from app.notifications.outbox import DROP, WAIT, Block, facts_text
from app.voting import governance
from app.voting.models import Ballot, Proposal
from app.voting.proposals import needs_text

log = logging.getLogger("commons.vote_chat")

MAX_LISTED = 10
RECENT = timedelta(days=14)
MAX_RECENT = 3
KEYCAPS = tuple(f"{n}\ufe0f\u20e3" for n in range(1, 7))  # 1️⃣ .. 6️⃣
ABSTAIN_KEY = "\U0001f937"  # 🤷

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
            .where(governance.is_open(), Proposal.closes_at > now)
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
    lines += [f"{KEYCAPS[i]} {o.label}" for i, o in enumerate(p.options)]
    lines.append(en.VOTE_CHAT_CLOSES.format(when=when_text(p.closes_at, tz)))
    return lines


def recent_votes(db: Session, now: datetime) -> list[Proposal]:
    """Votes that ended lately, newest first: members still talk about them."""
    ended = func.coalesce(Proposal.closed_at, Proposal.cancelled_at)
    return list(
        db.scalars(
            select(Proposal)
            .where(ended > now - RECENT)
            .order_by(ended.desc(), Proposal.id.desc())
            .limit(MAX_RECENT)
        )
    )


def for_model(db: Session, p: Proposal, tz: ZoneInfo) -> str:
    """One vote in one line, the same for everyone: nothing about who voted or how."""
    parts = [en.VOTE_CHAT_TITLE.format(id=p.id, question=p.question)]
    if p.why:
        parts.append(en.VOTE_MSG_WHY.format(why=p.why))
    parts.append(en.VOTE_MSG_BY.format(name=_proposer(p), kind=en.VOTE_KIND[p.secret]))
    parts.append(en.VOTE_ROOM_OPTIONS.format(options=" / ".join(o.label for o in p.options)))
    parts.append(en.VOTE_MSG_NEEDS.format(needs=needs_text(p)))
    if p.status == "open":
        parts.append(en.VOTE_CHAT_CLOSES.format(when=when_text(p.closes_at, tz)))
    elif p.status == "cancelled":
        parts.append(en.VOTE_STATE_CANCELLED)
    else:
        parts.append(en.VOTE_STATE_ENDED.format(decision=decision(db, p)))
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
            lines.append(_yours(db, p, member))
        blocks.append("\n".join(lines))
    footer = en.VOTE_CHAT_HOW if direct else en.VOTE_CHAT_DIRECT_ONLY
    return "\n\n".join([*blocks, footer])


def _yours(db: Session, p: Proposal, member: User) -> str:
    if not governance.has_voted(db, p, member):
        return en.VOTE_CHAT_NOT_VOTED
    if p.secret:
        return en.VOTE_CHAT_VOTED_HIDDEN
    mine = governance.current_vote(db, p, member)
    return en.VOTE_CHAT_YOURS.format(choice=_label(p, mine.option_id if mine else None))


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
    if p.secret:
        return en.VOTE_CHAT_RECORDED_HIDDEN.format(choice=label, question=question)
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
    return p.creator.display_name or p.creator.matrix_user_id.removeprefix("@").split(":", 1)[0]


KINDS = ("vote.opened", "vote.reminder", "vote.closed", "vote.cancelled")
TAPPABLE = ("vote.opened", "vote.reminder")


def _invitation(db: Session, n: Notification, p: Proposal, tz: ZoneInfo) -> list[Block]:
    head = (
        en.VOTE_MSG_OPENED.format(id=p.id)
        if n.kind == "vote.opened"
        else en.VOTE_MSG_REMINDER.format(id=p.id, time=f"{p.closes_at.astimezone(tz):%H:%M}")
    )
    top: Block = [head, p.question]
    if n.kind == "vote.reminder":
        top.append(en.VOTE_CHAT_NOT_VOTED)
    details: Block = [
        en.VOTE_MSG_WHY.format(why=p.why) if p.why else "",
        en.VOTE_MSG_BY.format(name=_proposer(p), kind=en.VOTE_KIND[p.secret]),
        en.VOTE_MSG_NEEDS.format(needs=needs_text(p)),
    ]
    options: Block = [
        en.VOTE_MSG_OPTIONS,
        *(f"{KEYCAPS[i]} {o.label}" for i, o in enumerate(p.options)),
    ]
    closes: Block = [en.VOTE_CHAT_CLOSES.format(when=when_text(p.closes_at, tz))]
    if p.secret:
        how = en.VOTE_CHAT_WRITE
    else:
        how = en.VOTE_CHAT_TAP.format(last=KEYCAPS[len(p.options) - 1], abstain=ABSTAIN_KEY)
    return [top, details, options, closes, [how]]


def closed_entry(db: Session, p: Proposal) -> DecisionLog | None:
    return db.scalar(
        select(DecisionLog).where(
            DecisionLog.kind == "proposal.closed",
            DecisionLog.payload_json["proposal_id"].as_integer() == p.id,
        )
    )


def outcome(db: Session, p: Proposal) -> str:
    """A closed vote's outcome as signed in the decision log ("decided" or why not)."""
    entry = closed_entry(db, p)
    if entry is not None:
        return entry.payload_json["outcome"]
    return governance.result(db, p).outcome


def _decision_unlogged(db: Session, p: Proposal) -> str:
    """Only for a close whose log entry can't be found: counted again, without its share."""
    counted = governance.result(db, p)
    return en.decision_text(counted.outcome, _label(p, counted.option_id), "?")


def decision(db: Session, p: Proposal) -> str:
    """A closed vote's result as signed in the decision log, in the words every place uses."""
    entry = closed_entry(db, p)
    return decision_of(entry.payload_json) if entry is not None else _decision_unlogged(db, p)


def _result(db: Session, p: Proposal) -> list[Block]:
    """The result as signed in the decision log."""
    entry = closed_entry(db, p)
    data: dict[str, Any] = entry.payload_json if entry is not None else {}
    head = en.VOTE_MSG_DECIDED if outcome(db, p) == "decided" else en.VOTE_MSG_UNDECIDED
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
    return [[head.format(id=p.id), p.question], [decision(db, p)], counts]


def _what_follows(db: Session, n: Notification, p: Proposal) -> list[Block]:
    """For the proposer of a vote with a winning answer, while tasks can be created."""
    if n.user_id != p.created_by or outcome(db, p) != "decided":
        return []
    if not features.parts(db, "vote_sections"):
        return []
    return [[en.VOTE_MSG_WHAT_FOLLOWS.format(id=p.id)]]


def _facts(db: Session, n: Notification, p: Proposal, tz: ZoneInfo) -> str:
    if n.kind == "vote.closed":
        return facts_text(_result(db, p) + _what_follows(db, n, p))
    if n.kind == "vote.cancelled":
        return facts_text(
            [
                [en.VOTE_MSG_CANCELLED.format(id=p.id), p.question],
                [en.VOTE_MSG_REASON.format(reason=p.cancel_reason)],
            ]
        )
    return facts_text(_invitation(db, n, p, tz))


def _has_voted(db: Session, p: Proposal, user_id: int) -> bool:
    return (
        db.scalar(
            select(Ballot.id).where(
                Ballot.proposal_id == p.id,
                Ballot.user_id == user_id,
                Ballot.cast_at.is_not(None),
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
    """The facts of a vote message for one member, as they are now."""
    p = _still_to_say(db, n, now)
    if p is None:
        return DROP
    if n.kind == "vote.reminder" and not _reminders_allowed(db, now, tz):
        return WAIT
    return {
        "facts": _facts(db, n, p, tz),
        "proposal_id": p.id,
        # Pre-react with these, and report the message so taps can be mapped.
        "keys": tap_keys(p) if n.kind in TAPPABLE and not p.secret else [],
    }


MESSAGES = dict.fromkeys(KINDS, vote_message)


def tap_keys(p: Proposal) -> list[str]:
    return [*KEYCAPS[: len(p.options)], ABSTAIN_KEY]


def announcement(db: Session, p: Proposal, tz: ZoneInfo) -> str:
    """The room post for a new vote. It never takes ballots: those stay in direct chats."""
    return facts_text(
        [
            [en.VOTE_ROOM_HEAD.format(id=p.id), p.question],
            [
                en.VOTE_MSG_WHY.format(why=p.why) if p.why else "",
                en.VOTE_MSG_BY.format(name=_proposer(p), kind=en.VOTE_KIND[p.secret]),
                en.VOTE_MSG_NEEDS.format(needs=needs_text(p)),
            ],
            [en.VOTE_ROOM_OPTIONS.format(options=" \u00b7 ".join(o.label for o in p.options))],
            [en.VOTE_CHAT_CLOSES.format(when=when_text(p.closes_at, tz))],
            [en.VOTE_ROOM_HOW],
        ]
    )


def room_result(db: Session, p: Proposal) -> str:
    if p.status == "cancelled":
        return facts_text(
            [
                [en.VOTE_MSG_CANCELLED.format(id=p.id), p.question],
                [en.VOTE_MSG_REASON.format(reason=p.cancel_reason)],
            ]
        )
    return facts_text(_result(db, p))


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
    if p is None or p.secret:  # a tap is stored unencrypted: never a secret ballot
        return None
    choice = _choice_for_key(p, key)
    if choice is None:
        return None
    return _record(db, member, p, choice, signer, now, tz)
