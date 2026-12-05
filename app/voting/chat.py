"""Votes in the chat: what Voting adds to the assistant (app/base/chat_parts.py).

Casting and cancelling in exact phrasings ("vote 12 yes", or an option of the vote
message replied to) needs no model. In the member's own words, the model proposes
a ballot and COMMONS asks before recording it. Asking all members something new
becomes a draft, opened only on a clear yes. Cancelling a vote is never the
model's to choose.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.base import members
from app.base.assistant_tools import Tool, one_of, optional, text
from app.base.chat_outcome import Outcome
from app.base.chat_parts import ChatPart, StateLines, Turn
from app.base.chat_text import clipped, is_question
from app.base.models import Member
from app.i18n import en
from app.voting import chat_proposal, governance, vote_chat
from app.voting.chat_proposal import Draft
from app.voting.models import Proposal
from app.voting.vote_chat import BallotRequest, CancelRequest, VoteRequest

VOTE = "vote_on_open_proposal"
PROPOSE = "create_new_proposal"


def tools(
    vote_ids: Sequence[int], vote_options: Sequence[str], vote_types: Sequence[str]
) -> list[Tool]:
    found = []
    if vote_ids:
        found.append(
            Tool(
                VOTE,
                "Record the member's vote, when they agree or disagree with it or pick an option.",
                {"vote_ref": one_of(vote_ids), "vote_choice": one_of(vote_options)},
            )
        )
    if vote_types:
        found.append(
            Tool(
                PROPOSE,
                "Ask all members something new, so that they can vote on it.",
                {
                    "question": text(140),
                    "options": optional({"type": "array", "items": text(80), "maxItems": 6}),
                    "vote_type": one_of(vote_types),
                    "reason_the_member_gave": optional(text(160)),
                    "amount": optional({"type": "number"}),
                },
            )
        )
    return found


@dataclass(frozen=True)
class Ballot:
    """A vote in the member's own words, waiting for their yes."""

    proposal_id: int
    choice: Any


@dataclass(frozen=True)
class Command:
    """A vote in an exact phrasing: list the votes, cast one or cancel one."""

    name: str
    vote: VoteRequest | None = None
    cancel: CancelRequest | None = None


def command(message: str) -> Command | None:
    """Votes in chat: strict phrasings, handled without the model."""
    cancel = vote_chat.parse_cancel(message)
    if cancel is not None:
        return Command("cancel_vote", cancel=cancel)
    vote = vote_chat.parse(message)
    if vote is not None:
        return Command("cast_vote", vote=vote) if vote.rest else Command("show_votes")
    return None


def ballot_request_from_model(data: dict[str, Any]) -> BallotRequest:
    ref = data.get("vote_ref")
    if isinstance(ref, bool) or not isinstance(ref, int):
        ref = None
    return BallotRequest(ref=ref, choice=clipped(data.get("vote_choice"), 120))


def _own_votes(db: Session, member: Member, votes: list[Proposal]) -> list[str]:
    """Whether the member voted on what is open, never how."""
    voted = [p for p in votes if governance.current_vote(db, p, member) is not None]
    lines = []
    for template, found in (
        (en.VOTE_STATE_VOTED, voted),
        (en.VOTE_STATE_NOT_VOTED, [p for p in votes if p not in voted]),
    ):
        if found:
            lines.append(template.format(votes=", ".join(f"#{p.id}" for p in found)))
    return lines


class VotingChat(ChatPart):
    position = 10

    def tools(self, db: Session, now: datetime) -> list[Tool]:
        votes = vote_chat.open_votes(db, now)
        labels = dict.fromkeys(o.label for p in votes for o in p.options)
        voting = chat_proposal.rules(db)
        return tools(
            [p.id for p in votes],
            [*labels, en.VOTES_ABSTAIN],
            [t.name for t in voting.types] if voting is not None else [],
        )

    def run(self, db: Session, turn: Turn, cmd: Command) -> str:
        if cmd.name == "show_votes":
            return vote_chat.listing(db, turn.member, direct=turn.direct, now=turn.now, tz=turn.tz)
        if turn.signer is None:
            return en.VOTE_CHAT_UNAVAILABLE
        if cmd.name == "cancel_vote" and cmd.cancel is not None:
            return vote_chat.cancel(db, turn.member, cmd.cancel, signer=turn.signer, now=turn.now)
        if cmd.name == "cast_vote" and cmd.vote is not None:
            return vote_chat.cast(
                db,
                turn.member,
                cmd.vote,
                direct=turn.direct,
                signer=turn.signer,
                now=turn.now,
                tz=turn.tz,
            )
        return en.ASSISTANT_NOT_UNDERSTOOD

    async def before_model(self, db: Session, turn: Turn) -> str | None:
        """An option of the vote replied to, "vote 12 yes", and cancelling a vote."""
        if turn.signer is None:
            return None
        message = turn.chat.text
        if turn.direct and turn.reply_to:
            ballot = vote_chat.answer(
                db,
                turn.member,
                turn.reply_to,
                message,
                room_id=turn.room_id,
                signer=turn.signer,
                now=turn.now,
                tz=turn.tz,
            )
            if ballot is not None:
                return ballot
        if vote_chat.parse_cancel(message) is not None:
            return self.run(db, turn, command(message))
        vote = vote_chat.parse(message)
        if vote is not None and vote_chat.names_an_option(db, vote, turn.now):
            return self.run(db, turn, command(message))
        return None

    def without_model(self, db: Session, turn: Turn) -> Outcome | None:
        cmd = command(turn.chat.text)
        return None if cmd is None else Outcome(self.run(db, turn, cmd), done=True)

    def carry_out(
        self, db: Session, turn: Turn, step: dict[str, Any], offer: Any
    ) -> Outcome | None:
        chat = turn.chat
        if step["tool"] == VOTE:
            if is_question(chat.text):
                return None
            ballot = ballot_request_from_model(step)
            outcome = self._offer_ballot(db, turn, ballot)
            voted = db.get(Proposal, ballot.ref) if ballot.ref else None
            outcome.misread = voted is not None and not vote_chat.is_about(
                voted, chat.text, chat.transcript()
            )
            return outcome
        if step["tool"] == PROPOSE:
            own = [t["content"] for t in chat.earlier if t["role"] == "user"]
            said = "\n".join([*own, chat.text])
            return chat_proposal.draft(db, turn.member, step, said, turn.now, turn.tz)
        return None

    def _offer_ballot(self, db: Session, turn: Turn, ballot: BallotRequest) -> Outcome:
        """Ask before recording: a vote is too important to rest on one reading."""
        if not turn.direct:
            return Outcome(en.VOTE_CHAT_DIRECT_ONLY)
        if members.other_member_named(db, turn.member, turn.chat.text, "vote"):
            return Outcome(en.VOTE_NL_ONLY_YOURS)
        reply, held = vote_chat.understand(db, ballot, now=turn.now, tz=turn.tz)
        if held is None:
            return Outcome(reply)
        return Outcome(reply, Ballot(*held), asks_first=True)

    def accept(self, db: Session, turn: Turn, offer: Any, *, by_model: bool) -> Outcome | None:
        if not isinstance(offer, Ballot | Draft):
            return None
        if isinstance(offer, Draft) and by_model and not chat_proposal.agrees(turn.chat.text):
            return None  # an open vote can't be taken back quietly: only a clear yes
        if turn.signer is None:
            return Outcome(en.VOTE_CHAT_UNAVAILABLE)
        if isinstance(offer, Draft):
            return chat_proposal.open_vote(
                db, turn.member, offer, signer=turn.signer, now=turn.now, tz=turn.tz
            )
        reply = vote_chat.confirm_ballot(
            db,
            turn.member,
            offer.proposal_id,
            offer.choice,
            signer=turn.signer,
            now=turn.now,
            tz=turn.tz,
        )
        return Outcome(reply, done=True)

    def declined(self, offer: Any) -> str | None:
        if isinstance(offer, Ballot):
            return en.VOTE_NL_DECLINED
        if isinstance(offer, Draft):
            return en.CHAT_PROPOSE_DECLINED
        return None

    def offer_note(self, offer: Any) -> str | None:
        # The offer itself names the choice, so it stays out of the model's chat.
        return en.VOTE_OFFER_FOR_MODEL if isinstance(offer, Ballot) else None

    def names_in_use(self, db: Session, now: datetime, without: frozenset[str]) -> list[str]:
        if VOTE in without:
            return []
        lines = []
        for p in vote_chat.open_votes(db, now):
            options = " / ".join(o.label for o in p.options)
            lines.append(f"- Vote #{p.id}, open: {p.question} ({options})")
        lines += [f"- Vote #{p.id}, ended: {p.question}" for p in vote_chat.recent_votes(db, now)]
        return lines

    def state(self, db: Session, member: Member, now: datetime, tz: ZoneInfo) -> list[StateLines]:
        votes = vote_chat.open_votes(db, now)[: vote_chat.MAX_LISTED]
        ended = vote_chat.recent_votes(db, now)
        return [
            StateLines(
                20,
                en.STATE_VOTES,
                "\n".join(vote_chat.for_model(p, tz) for p in votes) or en.VOTE_CHAT_NONE,
            ),
            StateLines(
                30, en.STATE_RECENT_VOTES, "\n".join(vote_chat.for_model(p, tz) for p in ended)
            ),
        ]

    def about_member(self, db: Session, member: Member, now: datetime, direct: bool) -> list[str]:
        if not direct:
            return []
        return _own_votes(db, member, vote_chat.open_votes(db, now)[: vote_chat.MAX_LISTED])

    def without_secrets(self, history: list[dict[str, str]]) -> list[dict[str, str]]:
        # How the member voted never reaches the model; what a vote is about does.
        return vote_chat.without_ballots(history)

    def hides(self, quoted: str) -> bool:
        return vote_chat.shows_ballot(quoted)


CHAT = VotingChat()
