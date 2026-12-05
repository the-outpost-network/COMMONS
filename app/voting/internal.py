"""The bot's side of Voting: which message shows which vote, and taps on it.

Like every /internal route, only reachable on the internal Docker network and only
with the service token.
"""

from __future__ import annotations

from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.base import community_room, members
from app.base.auth import DB
from app.base.internal import ServiceToken
from app.base.matrix_oauth import USER_ID_RE
from app.base.models import utcnow
from app.i18n import en
from app.voting import vote_chat

router = APIRouter(prefix="/internal")


class VoteMessage(BaseModel):
    proposal_id: int = Field(ge=1)
    kind: Literal["room", "direct"]
    room_id: str = Field(min_length=2, max_length=255, pattern=r"^![^\s]+$")
    event_id: str = Field(min_length=2, max_length=255, pattern=r"^\$[^\s]+$")
    # direct: the member the message was sent to (and the only one whose taps count)
    user_id: str | None = Field(default=None, max_length=255, pattern=USER_ID_RE.pattern)


class TapVote(BaseModel):
    sender: str = Field(max_length=255, pattern=USER_ID_RE.pattern)
    room_id: str = Field(min_length=2, max_length=255, pattern=r"^![^\s]+$")
    event_id: str = Field(min_length=2, max_length=255, pattern=r"^\$[^\s]+$")
    key: str = Field(min_length=1, max_length=16)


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


@router.post("/votes")
def tap_vote(body: TapVote, request: Request, db: DB, _: ServiceToken) -> dict[str, str | None]:
    """Internal (service token): a tap on a vote message, as the member who tapped.

    Counts only on the vote message in that member's own direct chat, through the
    normal cast_vote (channel matrix). A tap on any other message is not a ballot
    (reply null); a refusal comes back as the reply to post.
    """
    state = request.app.state
    if not vote_chat.is_vote_message(db, body.event_id):
        return {"reply": None}
    member = members.ensure_member(db, body.sender, state.settings.matrix_server_name)
    if member is None or not member.is_active:
        return {"reply": en.VOTE_TAP_NOT_A_MEMBER}
    db.commit()  # keep a membership that was just created
    if not state.tap_limit.allow(body.sender):
        return {"reply": en.VOTE_TAP_RATE_LIMITED}
    reply = vote_chat.tap(
        db,
        member,
        body.event_id,
        body.key,
        room_id=body.room_id,
        signer=state.log_signer,
        now=utcnow(),
        tz=ZoneInfo(state.settings.timezone),
    )
    return {"reply": reply}
