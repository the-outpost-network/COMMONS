"""Starting a vote from chat: "let's ask everyone where we celebrate new year".

Two steps, because everyone is told at once (app/base/drafts.py). The model fills in
`draft_vote`: question, options, type, and the reason and amount if the member gave
them; code writes them down as the member's draft. `open_vote` opens that draft, but
only one from an earlier message, so the member has seen it. Code opens it through
`governance.open_proposal`, the same as the website (`channel="matrix"`), with all
of its checks.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base import decision_log, drafts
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


def _amount(value: float | None) -> Decimal | None:
    if value is None or value <= 0:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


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
    vote_type: str | None,
    reason: str | None,
    amount: float | None,
    anonymous: bool,
    now: datetime,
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
    kind = next((t for t in voting.types if t.name == vote_type or t.slug == vote_type), None)
    kind = kind or voting.types[0]
    labels = [_clean(o, governance.LABEL_MAX) for o in options or []]
    labels = [o for o in dict.fromkeys(labels) if o and o.casefold() != governance.ABSTAIN]
    if len(labels) < governance.MIN_OPTIONS:
        labels = list(en.VOTES_DEFAULT_OPTIONS)
    value = _amount(amount) if kind.amount else None
    details: dict[str, Any] = {
        "question": question,
        "options": labels,
        "vote_type": kind.slug,
        "why": _clean(reason, governance.WHY_MAX),
        "amount": None if value is None else str(value),
        "amount_unknown": kind.amount and value is None,
        "anonymous": anonymous,
    }
    drafts.save(db, member, DRAFT, details, now)
    db.commit()
    return en.CHAT_PROPOSE_DRAFT.format(
        question=question,
        options=" / ".join(labels),
        kind=kind.name,
        amount=en.CHAT_PROPOSE_AMOUNT.format(amount=value) if value is not None else "",
    )


def open_draft(
    db: Session,
    member: User,
    *,
    signer: decision_log.Signer,
    now: datetime,
    tz: ZoneInfo,
) -> str:
    """Open the member's draft from an earlier message, for everyone."""
    waiting = drafts.waiting(db, member, DRAFT, now)
    if waiting is None:
        return en.CHAT_PROPOSE_NO_DRAFT
    if not drafts.from_earlier_message(waiting, now):
        return en.CHAT_PROPOSE_NOT_SEEN
    d = waiting.details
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
            vote_type_slug=d["vote_type"],
            signer=signer,
            channel="matrix",
            why=d["why"],
            amount=None if d["amount"] is None else Decimal(d["amount"]),
            amount_unknown=d["amount_unknown"],
            anonymous=d["anonymous"],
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
