"""Starting a vote from chat: "let's ask everyone where we celebrate new year".

The model fills in the `start_vote` tool: question, options, type, and the reason and
amount if the member gave them. Code opens it through `governance.open_proposal`, the
same as the website (`channel="matrix"`), with all of its checks.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base import decision_log
from app.base.community import Voting
from app.base.models import User
from app.i18n import en
from app.voting import governance, vote_chat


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


def start(
    db: Session,
    member: User,
    *,
    question: str,
    options: list[str] | None,
    vote_type: str | None,
    reason: str | None,
    amount: float | None,
    anonymous: bool,
    signer: decision_log.Signer,
    now: datetime,
    tz: ZoneInfo,
) -> str:
    """Open a vote for everyone, as `member`, and say what was opened."""
    voting = rules(db)
    if voting is None:
        return en.VOTES_NOT_CONFIGURED
    question = _clean(question, governance.QUESTION_MAX)
    if not question:
        return en.CHAT_PROPOSE_WHAT
    for p in vote_chat.open_votes(db, now):
        if p.question.casefold() == question.casefold():
            return en.CHAT_PROPOSE_ALREADY.format(id=p.id, question=p.question)
    kind = next((t for t in voting.types if t.name == vote_type or t.slug == vote_type), None)
    kind = kind or voting.types[0]
    labels = [_clean(o, governance.LABEL_MAX) for o in options or []]
    labels = [o for o in dict.fromkeys(labels) if o and o.casefold() != governance.ABSTAIN]
    if len(labels) < governance.MIN_OPTIONS:
        labels = list(en.VOTES_DEFAULT_OPTIONS)
    value = _amount(amount) if kind.amount else None
    try:
        p = governance.open_proposal(
            db,
            member,
            question,
            tuple(labels),
            vote_type_slug=kind.slug,
            signer=signer,
            channel="matrix",
            why=_clean(reason, governance.WHY_MAX),
            amount=value,
            amount_unknown=kind.amount and value is None,
            anonymous=anonymous,
            now=now,
            tz=tz,
        )
    except governance.GovernanceError as e:
        db.rollback()
        return en.CHAT_PROPOSE_REFUSED.format(reason=e)
    db.commit()
    return en.CHAT_PROPOSE_DONE.format(
        id=p.id,
        question=p.question,
        options=" / ".join(o.label for o in p.options),
        when=vote_chat.when_text(p.closes_at, tz),
    )
