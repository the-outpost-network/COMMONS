"""What other features may know about a vote that something follows from.

Voting's `votes` part: Tasks asks it whether a task may point at a vote, and for the
question to show next to the task. Tasks never imports Voting, so with Voting
switched off tasks show no vote.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.voting import vote_chat
from app.voting.models import Proposal


class Followups:
    def question(self, db: Session, proposal_id: int) -> str | None:
        """The vote's question, or None if there is no such vote."""
        p = db.get(Proposal, proposal_id)
        return p.question if p is not None else None

    def has_decision(self, db: Session, proposal_id: int) -> bool:
        """The vote has ended with a winning answer, as the decision log signed it."""
        p = db.get(Proposal, proposal_id)
        if p is None or p.status != "closed":
            return False
        return vote_chat.outcome(db, p) == "decided"


FOLLOWUPS = Followups()
