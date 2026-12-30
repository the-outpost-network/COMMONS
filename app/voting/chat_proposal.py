"""Starting a vote from chat: "let's ask everyone where we celebrate new year".

Two steps, because everyone is told at once (app/base/drafts.py). The model fills in
`draft_vote`: question, options, and the reason, how long it runs and whether it is
secret if the member said; code writes them down as the member's draft. `open_vote`
opens that draft, but only one from an earlier message, so the member has seen it.
Code opens it through
`governance.open_proposal`, the same as the website (`channel="matrix"`), with all
of its checks.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base import decision_log, drafts
from app.base.chat_parts import Turn
from app.base.community import Voting
from app.base.models import User
from app.i18n import en
from app.voting import governance, vote_chat

DRAFT = "vote"


def rules(db: Session) -> Voting | None:
    try:
        return governance.voting_rules(db)
    except governance.GovernanceError:
        return None


def _clean(value: str | None, limit: int) -> str:
    return " ".join((value or "").split())[:limit].strip()


def _already_open(db: Session, question: str, now: datetime) -> str | None:
    for p in vote_chat.open_votes(db, now):
        if p.question.casefold() == question.casefold():
            return en.CHAT_PROPOSE_ALREADY.format(id=p.id, question=p.question)
    return None


def draft(
    db: Session,
    member: User,
    *,
    question: str,
    options: list[str] | None,
    reason: str | None,
    secret: bool,
    days: int | None,
    now: datetime,
    tz: ZoneInfo,
) -> str:
    """Write the vote down as the member's draft, and say what it is."""
    voting = rules(db)
    if voting is None:
        return en.VOTES_NOT_CONFIGURED
    question = _clean(question, governance.QUESTION_MAX)
    if not question:
        return en.CHAT_PROPOSE_WHAT
    if (already := _already_open(db, question, now)) is not None:
        return already
    labels = [_clean(o, governance.LABEL_MAX) for o in options or []]
    labels = [o for o in dict.fromkeys(labels) if o and o.casefold() != governance.ABSTAIN]
    if len(labels) < governance.MIN_OPTIONS:
        labels = list(en.VOTES_DEFAULT_OPTIONS)
    if not isinstance(days, int) or not 1 <= days <= governance.MAX_DAYS:
        days = voting.duration_days
    details: dict[str, Any] = {
        "question": question,
        "options": labels,
        "why": _clean(reason, governance.WHY_MAX),
        "secret": bool(secret),
        "days": days,
    }
    drafts.save(db, member, DRAFT, details, now)
    db.commit()
    closes = governance.closing_time(now, days, tz).astimezone(tz)
    return en.CHAT_PROPOSE_DRAFT.format(
        question=question,
        options=" / ".join(labels),
        kind=en.CHAT_PROPOSE_KIND[bool(secret)],
        day=f"{closes:%A}, {closes.day} {closes:%B}",
    )


def open_draft(
    db: Session,
    turn: Turn,
    *,
    signer: decision_log.Signer,
) -> str:
    """Open the member's draft from an earlier message, for everyone."""
    member, now, tz = turn.member, turn.now, turn.tz
    waiting = drafts.waiting(db, member, DRAFT, now)
    if waiting is None:
        return en.CHAT_PROPOSE_NO_DRAFT
    if not drafts.from_earlier_message(waiting, now):
        return en.CHAT_PROPOSE_NOT_SEEN
    d = waiting.details
    if drafts.may_mean_something_else(db, turn, waiting, d["question"]):
        db.commit()
        return en.CHAT_PROPOSE_WHICH.format(question=d["question"])
    if (already := _already_open(db, d["question"], now)) is not None:
        drafts.used(db, waiting)
        db.commit()
        return already
    try:
        p = governance.open_proposal(
            db,
            member,
            d["question"],
            tuple(d["options"]),
            signer=signer,
            channel="matrix",
            why=d["why"],
            days=d.get("days"),
            secret=d.get("secret", False),
            now=now,
            tz=tz,
        )
    except governance.GovernanceError as e:
        db.rollback()
        return en.CHAT_PROPOSE_REFUSED.format(reason=e)
    drafts.used(db, waiting)
    db.commit()
    return en.CHAT_PROPOSE_DONE.format(
        id=p.id,
        question=p.question,
        options=" / ".join(o.label for o in p.options),
        when=vote_chat.when_text(p.closes_at, tz),
    )
