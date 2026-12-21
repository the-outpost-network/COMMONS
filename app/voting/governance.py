"""Votes: the one code path that opens, records, closes and cancels them.

The web, the Matrix bot and the closing scheduler call these functions, with
the same checks, as the acting member. Callers commit (except `close_due`,
which runs its own transactions); every step's decision-log entry is appended
in the same transaction, and events go out after the commit (`app.base.events`).

Rules (Votes PRD v0.1; defaults come from the `voting` config):
- any member who may propose opens a proposal: a question (max 140), an
  optional "why", 2 options plus up to `extra_options` more, how many days it
  runs, the required share (one of `REQUIRED_SHARES`: more than half, at least
  two thirds, at least three quarters, or everyone who votes) and whether it is
  secret. There is no discussion. The rules are copied onto the proposal, so a
  later config change can't alter a live vote;
- everyone who may vote when it opens gets a ballot; who may vote is fixed then;
- each of them votes for one option or abstains while the proposal is open.
  In an open vote the vote points at the ballot, everyone can see who chose
  what, and voting again changes the choice in place. In a secret vote the vote
  points at nothing, has a random id and no time, and is final: nothing in the
  database links it to a person. The log records the choice of an open vote,
  and of a secret one only that the person voted. At the close it gets the counts;
- a proposal closes when its window ends (`close_due`, run in the background)
  or as soon as every ballot is cast. Closing is idempotent; only the board or
  an admin cancels, with a reason.

The outcome is computed by `tally` from the proposal's own rule set:
- no votes cast (nobody voted, or everybody abstained): `no_votes`;
- fewer voters (abstentions count as voters) than `quorum_pct` of the ballots:
  `no_quorum` (the default config has no quorum);
- two or more options share the most votes: `tie`;
- the leading option doesn't have the required share of the votes cast,
  compared exactly (2 of 3 is at least two thirds): `below_threshold`;
- otherwise `decided`, for the leading option.
Every outcome except `decided` means no decision; it can be proposed again
right away. A vote opened before the four rules is decided by its own
`threshold_pct`: an answer needs more than that share.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Final, Literal
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.base import anchors, community, decision_log, features
from app.base.chain_verify import (  # noqa: F401  (NO_DECISION, Result re-exported)
    NO_DECISION,
    REQUIRED_SHARES,
    Result,
    tally,
)
from app.base.config import Settings
from app.base.events import Event, publish
from app.base.models import User, utcnow
from app.notifications import outbox
from app.notifications.models import Notification
from app.voting.models import (
    MAX_OPTIONS,
    MIN_OPTIONS,
    Ballot,
    Proposal,
    ProposalOption,
    Vote,
)
from app.voting.permissions import CANCEL_VOTES, PROPOSE, VOTE

log = logging.getLogger("commons.governance")

Channel = Literal["web", "matrix"]
CHANNELS = ("web", "matrix")
VOTING_KEY = community.VOTING_KEY
MAX_DAYS = community.MAX_VOTE_DAYS
QUESTION_MAX = 140
WHY_MAX = 1000
LABEL_MAX = 200
REASON_MAX = 500
CLOSE_CHECK_SECONDS = 60
CLOSING_TIME = time(23, 59)
DEFAULT_TZ = ZoneInfo(Settings.timezone)

ABSTAIN: Final = "abstain"
Choice = int | Literal["abstain"]


class GovernanceError(ValueError):
    pass


class NotAllowed(GovernanceError):
    pass


# --- tally (`Result` and `tally` live in app.base.chain_verify, shared with the
# offline verifier) ------------------------------------------------------------


def voters(db: Session) -> list[User]:
    """Everyone who may vote right now: active, with a role that has the right to."""
    active = db.scalars(select(User).where(User.deactivated_at.is_(None)).order_by(User.id))
    return [u for u in active if u.may(VOTE)]


def eligible_count(db: Session) -> int:
    """How many may vote on a proposal opened now."""
    return len(voters(db))


def ballot_count(db: Session, proposal: Proposal) -> int:
    """How many may vote on `proposal`: its ballots."""
    return db.scalar(
        select(func.count()).select_from(Ballot).where(Ballot.proposal_id == proposal.id)
    )


@dataclass(frozen=True)
class Standing:
    """Current counts of a proposal, from its ballots and votes."""

    counts: dict[int, int]  # option id -> votes, every option listed
    abstained: int
    eligible: int  # its ballots

    @property
    def cast(self) -> int:
        return sum(self.counts.values())

    @property
    def turnout(self) -> int:
        return self.cast + self.abstained


def standing(db: Session, proposal: Proposal) -> Standing:
    """Votes per option and abstentions right now; counts only, never names."""
    counts = {o.id: 0 for o in proposal.options}
    abstained = 0
    rows = db.execute(
        select(Vote.option_id, func.count())
        .where(Vote.proposal_id == proposal.id)
        .group_by(Vote.option_id)
    ).all()
    for option_id, n in rows:
        if option_id is None:
            abstained = n
        else:
            counts[option_id] = n
    return Standing(counts, abstained, ballot_count(db, proposal))


def result(db: Session, proposal: Proposal) -> Result:
    """The outcome counted from ballots and votes under the proposal's own rules."""
    now = standing(db, proposal)
    return tally(now.counts, now.eligible, proposal.quorum_pct, proposal.required, now.abstained)


def ballot_of(db: Session, proposal: Proposal, member: User) -> Ballot | None:
    return db.scalar(
        select(Ballot).where(Ballot.proposal_id == proposal.id, Ballot.user_id == member.id)
    )


def has_voted(db: Session, proposal: Proposal, member: User) -> bool:
    ballot = ballot_of(db, proposal, member)
    return ballot is not None and ballot.cast_at is not None


def current_vote(db: Session, proposal: Proposal, member: User) -> Vote | None:
    """`member`'s vote in an open vote. A secret vote can't be found: it has no name."""
    return db.scalar(
        select(Vote)
        .join(Ballot, Ballot.id == Vote.ballot_id)
        .where(Ballot.proposal_id == proposal.id, Ballot.user_id == member.id)
    )


def choices(db: Session, proposal: Proposal) -> dict[int, int | None]:
    """Who chose what in an open vote: user id -> option id (None = abstained)."""
    if proposal.secret:
        return {}
    rows = db.execute(
        select(Ballot.user_id, Vote.option_id)
        .join(Vote, Vote.ballot_id == Ballot.id)
        .where(Ballot.proposal_id == proposal.id)
    ).all()
    return dict(rows)


# --- helpers -----------------------------------------------------------------


def _pct(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


def _json_pct(value: Decimal | None) -> int | float | None:
    """A percentage as a plain JSON number (50, 66.67) for the log."""
    if value is None:
        return None
    return int(value) if value == value.to_integral_value() else float(value)


def _text(raw: str, what: str, limit: int, *, required: bool = True) -> str:
    value = " ".join((raw or "").split())
    if not value and required:
        raise GovernanceError(f"the {what} can't be empty")
    if len(value) > limit:
        raise GovernanceError(f"the {what} can be at most {limit} characters")
    return value


def check_required_share(rule: str) -> str:
    if rule not in REQUIRED_SHARES:
        raise GovernanceError("the required share must be one of: " + ", ".join(REQUIRED_SHARES))
    return rule


def _check_channel(channel: str) -> None:
    if channel not in CHANNELS:
        raise GovernanceError("unknown channel")


def _check_active(member: User) -> None:
    if not member.is_active:
        raise NotAllowed("your membership is deactivated")


def can_govern(member: User) -> bool:
    """Cancel proposals (the board and admins, unless the community changed that)."""
    return member.may(CANCEL_VOTES)


def _check_governs(member: User) -> None:
    _check_active(member)
    if not can_govern(member):
        raise NotAllowed("you may not cancel votes")


def _check_may(member: User, permission: str, doing: str) -> None:
    _check_active(member)
    if not member.may(permission):
        raise NotAllowed(f"you may not {doing}")


def voting_rules(db: Session) -> community.Voting:
    """The current voting defaults, checked."""
    raw = community.get(db, VOTING_KEY)
    if raw is None:
        raise GovernanceError("the voting rules are not configured")
    try:
        return community.Voting.model_validate(raw)
    except ValidationError:
        raise GovernanceError(
            "the voting rules are outdated or wrong; an admin has to fix them"
        ) from None


def _rule_entry(proposal: Proposal) -> dict[str, Any]:
    """The required share as the vote was opened with it, for its closing entry."""
    if proposal.required_share is not None:
        return {"required_share": proposal.required_share}
    return {"threshold_pct": _json_pct(proposal.threshold_pct)}


def _lock(db: Session, proposal_id: int) -> Proposal:
    """The proposal row, locked until commit: votes and closing queue up behind it."""
    proposal = db.scalar(
        select(Proposal)
        .where(Proposal.id == proposal_id)
        .with_for_update(of=Proposal)
        .execution_options(populate_existing=True)
    )
    if proposal is None:
        raise GovernanceError("there is no such proposal")
    return proposal


def _option_entries(proposal: Proposal) -> list[dict[str, Any]]:
    return [{"option_id": o.id, "position": o.position, "label": o.label} for o in proposal.options]


def label_of(proposal: Proposal, option_id: int | None) -> str | None:
    return next((o.label for o in proposal.options if o.id == option_id), None)


def get(db: Session, proposal_id: int) -> Proposal | None:
    return db.get(Proposal, proposal_id)


def is_open():
    """SQL: the proposal is neither closed nor cancelled."""
    return Proposal.closed_at.is_(None) & Proposal.cancelled_at.is_(None)


# --- opening -----------------------------------------------------------------


def closing_time(opens_at: datetime, days: int, tz: ZoneInfo) -> datetime:
    """23:59 local time on the day the full period ends, never less than `days` x 24 h."""
    earliest = opens_at + timedelta(days=days)
    day = earliest.astimezone(tz).date()
    closes = datetime.combine(day, CLOSING_TIME, tz)
    if closes < earliest:  # opened in the last minute of a day
        closes = datetime.combine(day + timedelta(days=1), CLOSING_TIME, tz)
    return closes.astimezone(UTC)


def _notify(db: Session, proposal: Proposal, kind: str, now: datetime) -> None:
    """Queue a private message to everyone with a ballot who may still vote (and, when
    it closes, to the proposer), in the same transaction as the change it announces."""
    holders = db.scalars(
        select(User)
        .join(Ballot, Ballot.user_id == User.id)
        .where(Ballot.proposal_id == proposal.id)
        .order_by(User.id)
    )
    told = [m for m in holders if m.may(VOTE)]
    # The proposer always hears how their vote ended, ballot or not.
    proposer = proposal.creator
    if kind == "closed" and proposer.is_active and proposer not in told:
        told.append(proposer)
    for member in told:
        outbox.queue(db, f"vote.{kind}", user=member, subject=("proposal", proposal.id), now=now)


def check_days(days: int) -> int:
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_DAYS:
        raise GovernanceError(f"a vote runs for 1 to {MAX_DAYS} days")
    return days


def open_proposal(
    db: Session,
    member: User,
    question: str,
    options: Sequence[str],
    *,
    signer: decision_log.Signer,
    channel: Channel,
    why: str = "",
    days: int | None = None,
    required_share: str | None = None,
    secret: bool = False,
    now: datetime | None = None,
    tz: ZoneInfo = DEFAULT_TZ,
) -> Proposal:
    """Open a proposal now; it closes at 23:59 (`tz`) once `days` have passed.

    `days` and `required_share` (one of `REQUIRED_SHARES`) default to the config's.
    Everyone who may vote now gets a ballot.
    """
    now = now or utcnow()
    _check_may(member, PROPOSE, "start a vote")
    _check_channel(channel)
    rules = voting_rules(db)
    question = _text(question, "question", QUESTION_MAX)
    why = _text(why, "explanation", WHY_MAX, required=False)
    labels = [_text(o, "option", LABEL_MAX) for o in options]
    most = min(MIN_OPTIONS + rules.extra_options, MAX_OPTIONS)
    if not MIN_OPTIONS <= len(labels) <= most:
        raise GovernanceError(f"a proposal needs {MIN_OPTIONS} to {most} options")
    if any(label.casefold() == ABSTAIN for label in labels):
        raise GovernanceError("“Abstain” is always offered; it can't be an option")
    if len({label.casefold() for label in labels}) != len(labels):
        raise GovernanceError("the options must be different from each other")
    days = check_days(rules.duration_days if days is None else days)
    quorum = None if rules.quorum_pct is None else _pct(rules.quorum_pct)
    rule = check_required_share(required_share or rules.required_share)
    if not isinstance(secret, bool):
        raise GovernanceError("a vote is open or secret")
    who = voters(db)
    if not who:
        raise GovernanceError("nobody may vote right now")

    proposal = Proposal(
        question=question,
        why=why,
        created_by=member.id,
        opens_at=now,
        closes_at=closing_time(now, days, tz),
        quorum_pct=quorum,
        required_share=rule,
        secret=secret,
    )
    db.add(proposal)
    db.flush()
    db.add_all(
        ProposalOption(proposal_id=proposal.id, position=i, label=label)
        for i, label in enumerate(labels, start=1)
    )
    db.add_all(Ballot(proposal_id=proposal.id, user_id=u.id) for u in who)
    db.flush()
    db.refresh(proposal)
    payload = {
        "proposal_id": proposal.id,
        "question": question,
        "why": why,
        "options": _option_entries(proposal),
        "ballots": "secret" if secret else "open",
        "secret": secret,
        "voters": [u.id for u in who],
        "opens_at": decision_log.format_ts(proposal.opens_at),
        "closes_at": decision_log.format_ts(proposal.closes_at),
        "quorum_pct": _json_pct(quorum),
        "required_share": rule,
        "channel": channel,
    }
    decision_log.append(db, signer, "proposal.opened", payload, member.id)
    _notify(db, proposal, "opened", now)
    publish(
        db,
        Event(
            "proposal.opened",
            {
                "proposal_id": proposal.id,
                "question": question,
                "options": [o.label for o in proposal.options],
                "secret": secret,
                "closes_at": proposal.closes_at.isoformat(),
            },
        ),
    )
    return proposal


# --- voting ------------------------------------------------------------------


def cast_vote(
    db: Session,
    member: User,
    proposal_id: int,
    choice: Choice,
    *,
    signer: decision_log.Signer,
    channel: Channel,
    now: datetime | None = None,
) -> Vote:
    """Vote for an option id or `ABSTAIN` as `member`, or change an open vote.

    Only someone with a ballot votes. In an open vote the same choice again is a
    no-op and the log records the choice; in a secret vote the vote is final and
    the log records only that `member` voted. Closes the proposal right away when
    every ballot is cast.
    """
    now = now or utcnow()
    _check_may(member, VOTE, "vote")
    _check_channel(channel)
    proposal = _lock(db, proposal_id)
    if proposal.status != "open":
        raise GovernanceError(f"this proposal is {proposal.status}; votes are no longer taken")
    if now >= proposal.closes_at:
        raise GovernanceError("voting on this proposal has ended")
    if now < proposal.opens_at:
        raise GovernanceError("voting on this proposal hasn't started")
    if choice == ABSTAIN:
        option_id = None
    elif isinstance(choice, int) and not isinstance(choice, bool) and label_of(proposal, choice):
        option_id = choice
    else:
        raise GovernanceError("that is not one of this proposal's options")
    ballot = ballot_of(db, proposal, member)
    if ballot is None:
        raise NotAllowed("you could not vote yet when this vote opened, so you have no ballot")
    if proposal.secret and ballot.cast_at is not None:
        raise GovernanceError("you have voted; in a secret vote that is final")

    vote = None if proposal.secret else current_vote(db, proposal, member)
    if vote is not None and vote.option_id == option_id:
        return vote
    changed = vote is not None
    if vote is not None:
        vote.option_id = option_id
    else:
        vote = Vote(
            proposal_id=proposal.id,
            option_id=option_id,
            ballot_id=None if proposal.secret else ballot.id,
        )
        db.add(vote)
        ballot.cast_at = now
    db.flush()
    kind = "vote.changed" if changed else "vote.cast"
    payload: dict[str, Any] = {
        "proposal_id": proposal.id,
        "question": proposal.question,
        "member_id": member.id,
        "matrix_user_id": member.matrix_user_id,
        "channel": channel,
    }
    if not proposal.secret:
        payload["option_id"] = option_id
    decision_log.append(db, signer, kind, payload, member.id)
    publish(
        db,
        Event(
            kind,
            {"proposal_id": proposal.id, "member_id": member.id, "channel": channel},
        ),
    )
    if _all_cast(db, proposal):
        _close(db, proposal, signer, now, trigger="all_voted")
    return vote


def _all_cast(db: Session, proposal: Proposal) -> bool:
    return not db.scalar(
        select(func.count())
        .select_from(Ballot)
        .where(Ballot.proposal_id == proposal.id, Ballot.cast_at.is_(None))
    )


# --- closing and cancelling -------------------------------------------------


def _close(
    db: Session, proposal: Proposal, signer: decision_log.Signer, now: datetime, *, trigger: str
) -> Result:
    counted = result(db, proposal)
    # Voting ended at the closing time at the latest, however late this runs.
    proposal.closed_at = min(now, proposal.closes_at)
    db.flush()
    payload = {
        "proposal_id": proposal.id,
        "question": proposal.question,
        "trigger": trigger,  # window_ended or all_voted
        "tally": [
            {"option_id": o.id, "label": o.label, "votes": counted.counts[o.id]}
            for o in proposal.options
        ],
        "cast": counted.cast,
        "abstained": counted.abstained,
        "turnout": counted.turnout,
        "eligible": counted.eligible,
        "quorum_pct": _json_pct(proposal.quorum_pct),
        **_rule_entry(proposal),
        "quorum_met": counted.quorum_met,
        "outcome": counted.outcome,
        "result": "passed" if counted.decided else "rejected",
        "outcome_option_id": counted.option_id,
        "outcome_label": label_of(proposal, counted.option_id),
    }
    # Closing follows the rules, not a person: no actor.
    decision_log.append(db, signer, "proposal.closed", payload, None)
    # Members get the fingerprint of this close in the community room.
    anchors.anchor(db, signer, "proposal.closed", proposal_id=proposal.id)
    _notify(db, proposal, "closed", now)
    publish(
        db,
        Event(
            "proposal.closed",
            {
                "proposal_id": proposal.id,
                "question": proposal.question,
                "outcome": counted.outcome,
                "outcome_label": payload["outcome_label"],
                "tally": payload["tally"],
                "cast": counted.cast,
                "abstained": counted.abstained,
                "eligible": counted.eligible,
            },
        ),
    )
    return counted


def close_if_due(
    db: Session, proposal_id: int, *, signer: decision_log.Signer, now: datetime | None = None
) -> Result | None:
    """Close the proposal if its window has ended. Idempotent: None if nothing to do."""
    now = now or utcnow()
    proposal = _lock(db, proposal_id)
    if proposal.status != "open" or now < proposal.closes_at:
        return None
    return _close(db, proposal, signer, now, trigger="window_ended")


def close_due(
    make_session: sessionmaker[Session],
    signer: decision_log.Signer,
    now: datetime | None = None,
) -> int:
    """Close every open proposal whose window has ended, one transaction each."""
    now = now or utcnow()
    with make_session() as db:
        due = db.scalars(select(Proposal.id).where(is_open(), Proposal.closes_at <= now)).all()
    closed = 0
    for proposal_id in due:
        try:
            with make_session() as db, db.begin():
                if close_if_due(db, proposal_id, signer=signer, now=now) is not None:
                    closed += 1
        except Exception:
            log.exception("closing proposal %s failed", proposal_id)
    return closed


def in_reminder_window(rules: community.Voting, now: datetime, tz: ZoneInfo) -> bool:
    start, end = rules.reminder_window
    return start <= now.astimezone(tz).time() <= end


def due_reminder(
    rules: community.Voting, opens_at: datetime, closes_at: datetime, now: datetime, tz: ZoneInfo
) -> time | None:
    """The latest reminder time of the closing day that has passed, if one may go out now."""
    if now >= closes_at or not in_reminder_window(rules, now, tz):
        return None
    day = closes_at.astimezone(tz).date()
    due = [
        t
        for t in rules.reminder_times
        if opens_at < datetime.combine(day, t, tz) <= now
        and datetime.combine(day, t, tz) < closes_at
    ]
    return max(due, default=None)


def queue_reminders(
    make_session: sessionmaker[Session], now: datetime | None = None, tz: ZoneInfo = DEFAULT_TZ
) -> int:
    """Queue reminders due on a vote's closing day (`voting.reminder_times`, local time).

    If several are due at once (the box was off), only the latest counts. Nothing is
    queued outside `voting.reminder_window`.
    """
    now = now or utcnow()
    queued = 0
    with make_session() as db, db.begin():
        rules = voting_rules(db)
        votes = db.scalars(select(Proposal).where(is_open(), Proposal.closes_at > now)).all()
        for proposal in votes:
            due = due_reminder(rules, proposal.opens_at, proposal.closes_at, now, tz)
            if due is None:
                continue
            minute = due.hour * 60 + due.minute
            already = db.scalar(
                select(Notification.id)
                .where(
                    Notification.kind == "vote.reminder",
                    Notification.subject_kind == "proposal",
                    Notification.subject_id == proposal.id,
                    Notification.details["minute"].as_integer() == minute,
                )
                .limit(1)
            )
            if already is not None:
                continue
            for member in db.scalars(
                select(User)
                .join(Ballot, Ballot.user_id == User.id)
                .where(Ballot.proposal_id == proposal.id, Ballot.cast_at.is_(None))
                .order_by(User.id)
            ):
                if member.may(VOTE):
                    outbox.queue(
                        db,
                        "vote.reminder",
                        user=member,
                        subject=("proposal", proposal.id),
                        details={"minute": minute},
                        now=now,
                    )
            queued += 1
    return queued


async def run_closer(
    make_session: sessionmaker[Session],
    signer: decision_log.Signer,
    interval: float = CLOSE_CHECK_SECONDS,
    tz: ZoneInfo = DEFAULT_TZ,
) -> None:
    """Background loop started by the app's lifespan (like the weather refresh)."""
    while True:
        if await asyncio.to_thread(features.is_on_now, make_session, "voting"):
            try:
                await asyncio.to_thread(close_due, make_session, signer)
            except Exception:
                log.exception("closing due proposals failed")
            try:
                await asyncio.to_thread(queue_reminders, make_session, None, tz)
            except Exception:
                log.exception("queueing vote reminders failed")
        await asyncio.sleep(interval)


def cancel_proposal(
    db: Session,
    member: User,
    proposal_id: int,
    reason: str,
    *,
    signer: decision_log.Signer,
    channel: Channel,
    now: datetime | None = None,
) -> Proposal:
    """Withdraw an open proposal (board or admin, with a reason). No outcome is computed."""
    now = now or utcnow()
    _check_governs(member)
    _check_channel(channel)
    reason = _text(reason, "reason", REASON_MAX)
    proposal = _lock(db, proposal_id)
    if proposal.status != "open":
        raise GovernanceError(f"this proposal is already {proposal.status}")
    proposal.cancelled_at = now
    proposal.cancel_reason = reason
    db.flush()
    decision_log.append(
        db,
        signer,
        "proposal.cancelled",
        {
            "proposal_id": proposal.id,
            "question": proposal.question,
            "reason": reason,
            "channel": channel,
        },
        member.id,
    )
    _notify(db, proposal, "cancelled", now)
    publish(
        db,
        Event(
            "proposal.cancelled",
            {"proposal_id": proposal.id, "question": proposal.question, "reason": reason},
        ),
    )
    return proposal
