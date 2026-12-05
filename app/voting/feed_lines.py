"""How Voting reads in the COMMONS room."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.base.community import timezone
from app.base.events import Event
from app.voting import vote_chat
from app.voting.models import Proposal


def _vote_item(db: Session, e: Event) -> dict[str, Any] | None:
    """A vote in the COMMONS room: the announcement, then the result as a reply to it.

    Ballots are never taken here: the room post points members to their direct chat.
    """
    p = db.get(Proposal, e.data.get("proposal_id"))
    if p is None:
        return None
    if e.kind == "proposal.opened":
        text, html = vote_chat.announcement(db, p, timezone(db))
        return {"member_id": None, "summary": text, "text": text, "html": html, "proposal_id": p.id}
    text, html = vote_chat.room_result(db, p)
    shown = vote_chat.announced(db, p.id)
    return {
        "member_id": None,
        "summary": text,
        "text": text,
        "html": html,
        "proposal_id": p.id,
        "reply_room": shown.room_id if shown else None,
        "reply_to": shown.event_id if shown else None,
    }


LINES = {
    "proposal.opened": _vote_item,
    "proposal.closed": _vote_item,
    "proposal.cancelled": _vote_item,
}
