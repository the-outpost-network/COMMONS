"""The bot's side of Voting: which message shows which vote. Taps on one come in through
Notifications (app/notifications/taps.py).

Like every /internal route, only reachable on the internal Docker network and only
with the service token.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.base import community_room
from app.base.auth import DB
from app.base.internal import ServiceToken
from app.base.matrix_oauth import USER_ID_RE
from app.base.models import utcnow
from app.voting import vote_chat

router = APIRouter(prefix="/internal")


class VoteMessage(BaseModel):
    proposal_id: int = Field(ge=1)
    kind: Literal["room", "direct"]
    room_id: str = Field(min_length=2, max_length=255, pattern=r"^![^\s]+$")
    event_id: str = Field(min_length=2, max_length=255, pattern=r"^\$[^\s]+$")
    # direct: the member the message was sent to (and the only one whose taps count)
    user_id: str | None = Field(default=None, max_length=255, pattern=USER_ID_RE.pattern)


@router.post("/vote-messages")
def vote_message(body: VoteMessage, db: DB, _: ServiceToken) -> dict[str, bool]:
    """Internal (service token): which Matrix message shows which vote."""
    if (body.kind == "direct") != (body.user_id is not None):
        raise HTTPException(status_code=400, detail="user_id is for direct messages only")
    if body.kind == "direct" and community_room.is_shared_room(db, body.room_id):
        raise HTTPException(status_code=400, detail="the community room is not a private chat")
    if not vote_chat.remember_message(
        db, body.proposal_id, body.kind, body.room_id, body.event_id, body.user_id, utcnow()
    ):
        raise HTTPException(status_code=404, detail="unknown vote or member")
    db.commit()
    return {"ok": True}
