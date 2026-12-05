"""Internal API for the Matrix bot: /internal/*.

Reachable only on the internal Docker network (Caddy answers 404 for /internal
on every public host). Every route also requires the service token from the
`internal_api_token` secret. The bot passes the Matrix id of the member who
wrote the message; the app looks the member up and acts with *their* rights.
"""

from __future__ import annotations

import hmac
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.base import community_room, members
from app.base.auth import DB
from app.base.matrix_oauth import USER_ID_RE

router = APIRouter(prefix="/internal")


def require_service_token(request: Request) -> None:
    """Guard: the caller must present the internal service token."""
    expected: str | None = request.app.state.internal_token
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if (
        not expected
        or scheme.lower() != "bearer"
        or not token
        or not hmac.compare_digest(token.encode(), expected.encode())
    ):
        raise HTTPException(status_code=401, detail="unauthorized")


ServiceToken = Annotated[None, Depends(require_service_token)]


class ChatLine(BaseModel):
    """One earlier message of the chat: from the member ("user"), from COMMONS
    ("assistant") or, in a shared room, from someone else ("other")."""

    role: Literal["user", "assistant", "other"]
    text: str = Field(min_length=1, max_length=4_000)
    # other: who wrote it
    sender: str | None = Field(default=None, max_length=255, pattern=USER_ID_RE.pattern)


class AssistantRequest(BaseModel):
    sender: str = Field(max_length=255, pattern=USER_ID_RE.pattern)
    room_id: str = Field(min_length=2, max_length=255, pattern=r"^![^\s]+$")
    text: str = Field(min_length=1, max_length=10_000)
    # True only for a 1:1 chat with the bot; ballots are refused anywhere else.
    direct: bool = False
    # The chat before this message, oldest first, as the bot read it from the room.
    history: list[ChatLine] = Field(default_factory=list, max_length=20)
    # The message this one replies to, if any: naming an option in reply to a vote
    # message in a direct chat is a ballot.
    reply_to: str | None = Field(default=None, max_length=255, pattern=r"^\$[^\s]+$")
    # What that message says, for the model.
    quoted: str = Field(default="", max_length=4_000)


class AssistantReply(BaseModel):
    reply: str


@router.post("/assistant")
async def assistant(
    body: AssistantRequest, request: Request, db: DB, _: ServiceToken
) -> AssistantReply:
    """Internal (service token): answer one chat message as the sending member."""
    history = [
        {"role": h.role, "content": h.text, "name": members.name_for(db, h.sender)}
        for h in body.history
    ]
    reply = await request.app.state.assistant.handle(
        db,
        body.sender,
        body.room_id,
        body.text,
        history,
        # The COMMONS room is shared, however few are in it: never a private chat.
        direct=body.direct and not community_room.is_shared_room(db, body.room_id),
        reply_to=body.reply_to,
        quoted=body.quoted,
    )
    return AssistantReply(reply=reply)
