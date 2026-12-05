"""Starting a vote from chat: "let's vote on whether we should buy another theatre".

The model writes the draft: question, options, type, and the reason and amount if the
member gave them. Code keeps only what the member's own messages back up, shows the
whole draft, and opens it through `governance.open_proposal` (the same as the website,
`channel="matrix"`) when the member agrees. An open vote can't be edited, everyone is
told about it and it stays in the decision log, so nothing opens on the model's reading
alone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base import decision_log
from app.base.chat_outcome import Outcome
from app.base.community import Voting
from app.base.models import Member
from app.i18n import en
from app.resources import chat_ledger
from app.voting import governance, vote_chat


@dataclass(frozen=True)
class Draft:
    """A vote that opens when the member says yes."""

    question: str
    options: tuple[str, ...]
    vote_type: str  # slug
    why: str = ""
    amount: Decimal | None = None
    anonymous: bool = False


_WORD = re.compile(r"[^\W\d_]{3,}")
_OPTIONS_IN_IT = re.compile(r"\s*\([^()]*/[^()]*\)")
_THOUSANDS = re.compile(r"\b(\d+(?:[.,]\d+)?)\s?k\b", re.IGNORECASE)
_AGREES = re.compile(
    r"^\W*(?:yes|yeah|yep|yup|ja|jep|jup|sure|ok|okay|perfect|great|good|looks\s+good|sounds\s+good"
    r"|go|do\s+it|open\s+it|please\s+do)\b",
    re.IGNORECASE,
)
_WANTS_A_CHANGE = re.compile(
    r"\d|\?|\b(?:but|except|instead|change|add|remove|not|don'?t|wait|only|with|without|make|no)\b",
    re.IGNORECASE,
)


def agrees(text: str) -> bool:
    """ "yes, open it", "looks good": nothing but agreement."""
    return bool(_AGREES.match(text)) and not _WANTS_A_CHANGE.search(text.replace("\u2019", "'"))


def rules(db: Session) -> Voting | None:
    try:
        return governance.voting_rules(db)
    except governance.GovernanceError:
        return None


def _stems(text: str) -> set[str]:
    """Word beginnings, so "buying a theatre" backs up "buy another theater"."""
    return {w[:4] for w in _WORD.findall(text.casefold())}


def _backed_up(text: str, said: str, share: float) -> bool:
    stems = _stems(text)
    return bool(stems) and len(stems & _stems(said)) >= share * len(stems)


def _clean(value: Any, limit: int) -> str:
    return " ".join(value.split())[:limit].strip() if isinstance(value, str) else ""


def _options(value: Any, said: str, most: int) -> tuple[str, ...]:
    labels = [_clean(o, governance.LABEL_MAX) for o in value] if isinstance(value, list) else []
    labels = [o for o in dict.fromkeys(labels) if o and o.casefold() != governance.ABSTAIN]
    plain = {o.casefold() for o in en.VOTES_DEFAULT_OPTIONS}
    backed = all(o.casefold() in plain or o.casefold() in said.casefold() for o in labels)
    if len(labels) < governance.MIN_OPTIONS or len(labels) > most or not backed:
        return tuple(en.VOTES_DEFAULT_OPTIONS)
    return tuple(labels)


def _amount(value: Any, said: str) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        return None
    thousands = {float(n.replace(",", ".")) * 1000 for n in _THOUSANDS.findall(said)}
    if float(value) not in chat_ledger.numbers_in(said) | thousands:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def draft(
    db: Session, member: Member, data: dict[str, Any], said: str, now: datetime, tz: ZoneInfo
) -> Outcome:
    """Show the vote as it would open. `said`: the member's own messages in this chat."""
    voting = rules(db)
    if voting is None:
        return Outcome(en.VOTES_NOT_CONFIGURED)
    # One question, without the options or remarks a small model likes to add.
    asked, mark, _ = _OPTIONS_IN_IT.sub("", _clean(data.get("question"), 300)).partition("?")
    question = (asked.strip() + mark)[: governance.QUESTION_MAX]
    if not _backed_up(question, said, 0.5):
        return Outcome(en.CHAT_PROPOSE_WHAT)
    if question[-1] not in "?!.":
        question = question[: governance.QUESTION_MAX - 1] + "?"
    for p in vote_chat.open_votes(db, now):
        if p.question.casefold() == question.casefold():
            return Outcome(en.CHAT_PROPOSE_ALREADY.format(id=p.id, question=p.question))
    kind = next((t for t in voting.types if t.name == data.get("vote_type")), voting.types[0])
    amount = _amount(data.get("amount"), said)
    if amount is not None and not kind.amount:  # a price: a vote about spending
        kind = next((t for t in voting.types if t.amount), kind)
    why = _clean(data.get("reason_the_member_gave"), governance.WHY_MAX)
    if not _backed_up(why, said, 0.7) or _stems(why) <= _stems(question):
        why = ""
    most = min(governance.MIN_OPTIONS + voting.extra_options, governance.MAX_OPTIONS)
    d = Draft(
        question=question,
        options=_options(data.get("options"), said, most),
        vote_type=kind.slug,
        why=why,
        amount=amount if kind.amount else None,
        anonymous=bool(re.search(r"\banonymous", said, re.IGNORECASE)),
    )
    lines = [en.CHAT_PROPOSE_QUESTION.format(question=d.question)]
    if d.why:
        lines.append(en.VOTE_MSG_WHY.format(why=d.why))
    if kind.amount:
        if d.amount is None:
            lines.append(en.VOTES_AMOUNT_UNKNOWN)
        else:
            lines.append(en.VOTE_CHAT_AMOUNT.format(amount=f"{d.amount:,f} {voting.currency}"))
    lines.append(en.VOTE_ROOM_OPTIONS.format(options=" / ".join(d.options)))
    lines.append(en.CHAT_PROPOSE_TYPE.format(type=kind.name))
    closes = governance.closing_time(now, kind.duration_days, tz)
    lines.append(en.VOTE_CHAT_CLOSES.format(when=vote_chat.when_text(closes, tz)))
    if d.anonymous:
        lines.append(en.CHAT_PROPOSE_ANONYMOUS)
    return Outcome(en.CHAT_PROPOSE_CONFIRM.format(draft="\n".join(lines)), d)


def open_vote(
    db: Session,
    member: Member,
    d: Draft,
    *,
    signer: decision_log.Signer,
    now: datetime,
    tz: ZoneInfo,
) -> Outcome:
    """The member agreed to the draft: open it, with every check the website has."""
    try:
        kind = governance.vote_type(governance.voting_rules(db), d.vote_type)
        p = governance.open_proposal(
            db,
            member,
            d.question,
            d.options,
            vote_type_slug=d.vote_type,
            signer=signer,
            channel="matrix",
            why=d.why,
            amount=d.amount,
            amount_unknown=kind.amount and d.amount is None,
            anonymous=d.anonymous,
            now=now,
            tz=tz,
        )
    except governance.GovernanceError as e:
        db.rollback()
        return Outcome(en.CHAT_PROPOSE_REFUSED.format(reason=e))
    db.commit()
    return Outcome(
        en.CHAT_PROPOSE_DONE.format(
            id=p.id, question=p.question, when=vote_chat.when_text(p.closes_at, tz)
        ),
        done=True,
    )
