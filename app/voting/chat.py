"""Votes in the chat: what Voting adds to the assistant (app/base/chat_parts.py).

Tools to see the votes, to vote, to draft a vote and open it once the member has seen
the draft (app/voting/chat_proposal.py) and, for the board, to cancel one, always as
the member who is writing and through `governance`, like the web.

A vote is only taken in a direct chat with COMMONS, because in a shared room the
message itself would show the choice. Its confirmation is the reply as code writes it,
and it is left out of what the model reads later (`vote_chat.without_ballots`): how a
member voted is never kept in the chat history, in an open vote or a secret one.
"""

from __future__ import annotations

from langchain_core.messages import BaseMessage, ToolMessage
from langchain_core.tools import BaseTool
from sqlalchemy.orm import Session

from app.base.assistant_tools import tool
from app.base.chat_parts import ChatPart, Turn
from app.i18n import en
from app.voting import chat_proposal, governance, vote_chat
from app.voting.models import Proposal
from app.voting.permissions import PROPOSE


class VotingChat(ChatPart):
    position = 10

    def tools(self, db: Session, turn: Turn) -> list[BaseTool]:
        member, now, tz, signer = turn.member, turn.now, turn.tz, turn.signer
        voting = chat_proposal.rules(db)
        if voting is None:
            return []

        def votes() -> str:
            """The votes that are open now, with their numbers, options and closing times, \
and in a direct chat whether the member has voted."""
            return vote_chat.listing(db, member, direct=turn.direct, now=now, tz=tz)

        def vote(vote_number: int, choice: str) -> str:
            """Record the member's own vote on a vote that is still running. In an open \
vote they can change it until it closes; in a secret vote it is final.

            Args:
                vote_number: The vote's number (#12).
                choice: One of the vote's options, exactly as written, or "abstain".
            """
            if signer is None:
                return en.VOTE_CHAT_UNAVAILABLE
            return vote_chat.cast(db, member, vote_number, choice, signer=signer, now=now, tz=tz)

        def draft_vote(
            question: str,
            options: str = "",
            reason: str = "",
            secret: bool = False,
            days: int = 0,
        ) -> str:
            """Write down a new vote that puts a question to all members, who then choose \
between the options. It is only a draft: show it to the member. Once they say yes, \
open_vote opens it.

            Args:
                question: The question for everyone, as one short sentence.
                options: The answers to choose from, separated by commas. Empty for Yes and No.
                reason: Why, in the member's own words, if they gave a reason.
                secret: True if the member asked for a secret vote, where nobody sees who \
chose what. Otherwise it is an open vote, where everyone does.
                days: How many days voting runs, if the member said. 0 for the default.
            """
            return chat_proposal.draft(
                db,
                member,
                question=question,
                options=[o.strip() for o in options.split(",") if o.strip()] or None,
                reason=reason or None,
                secret=secret,
                days=days or None,
                now=now,
                tz=tz,
            )

        def open_vote() -> str:
            """Open the vote the member drafted and agreed to: everyone is told at once, \
and it can't be changed after."""
            if signer is None:
                return en.VOTE_CHAT_UNAVAILABLE
            return chat_proposal.open_draft(db, member, signer=signer, now=now, tz=tz)

        def cancel_vote(vote_number: int, reason: str) -> str:
            """Cancel an open vote. Only for the board and admins, and only with a reason, \
which every member is told.

            Args:
                vote_number: The vote's number (#12).
                reason: Why it is cancelled, in the member's own words.
            """
            if signer is None:
                return en.VOTE_CHAT_UNAVAILABLE
            return vote_chat.cancel(db, member, vote_number, reason, signer=signer, now=now)

        draft = tool(draft_vote)
        found = [tool(votes)]
        if turn.direct:
            found.append(tool(vote, return_direct=True))
        if member.may(PROPOSE):
            found += [draft, tool(open_vote)]
        if governance.can_govern(member):
            found.append(tool(cancel_vote))
        return found

    def look_up(self, db: Session, turn: Turn, words: str) -> list[str]:
        found: list[Proposal] = []
        for p in [*vote_chat.open_votes(db, turn.now), *vote_chat.recent_votes(db, turn.now)]:
            if vote_chat.is_named(p, words) and p not in found:
                found.append(p)
        return [vote_chat.for_model(db, p, turn.tz) for p in found]

    def without_secrets(self, history: list[dict[str, str]]) -> list[dict[str, str]]:
        # How the member voted never reaches the model; what a vote is about does.
        return vote_chat.without_ballots(history)

    def keeps_out(self, turn: list[BaseMessage]) -> bool:
        # A turn that cast a ballot is never kept: how the member voted stays secret.
        return any(isinstance(m, ToolMessage) and m.name == "vote" for m in turn)

    def hides(self, quoted: str) -> bool:
        return vote_chat.shows_ballot(quoted)


CHAT = VotingChat()
