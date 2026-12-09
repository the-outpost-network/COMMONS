"""How Voting reads in the COMMONS room."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.base.community import timezone
from app.base.events import Event
from app.notifications.feed import RoomLine
from app.notifications.models import Notification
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
        return {"summary": text, "text": text, "html": html, "proposal_id": p.id}
    text, html = vote_chat.room_result(db, p)
    return {"summary": text, "text": text, "html": html, "proposal_id": p.id}


def _reply_to_announcement(db: Session, n: Notification) -> dict[str, Any]:
    """The result replies to the announcement, once the bot has said where that is."""
    shown = vote_chat.announced(db, n.subject_id)
    return {
        "reply_room": shown.details.get("room_id") if shown else None,
        "reply_to": shown.chat_message_id if shown else None,
    }


LINES = {
    "proposal.opened": RoomLine(("proposal", "proposal_id"), _vote_item),
    "proposal.closed": RoomLine(("proposal", "proposal_id"), _vote_item, _reply_to_announcement),
    "proposal.cancelled": RoomLine(("proposal", "proposal_id"), _vote_item, _reply_to_announcement),
}
