"""The bot's side of Notifications: /internal/notifications, /internal/taps,
/internal/events.

Like every /internal route, only reachable on the internal Docker network and only
with the service token.
"""

from __future__ import annotations

from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Header, HTTPException, Path, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.base import community_room, members
from app.base.auth import DB
from app.base.internal import ServiceToken
from app.base.matrix_oauth import USER_ID_RE
from app.base.models import utcnow
from app.i18n import en
from app.notifications import backup_alert, outbox, stream, taps

router = APIRouter(prefix="/internal")


class Notification(BaseModel):
    id: int
    # None until COMMONS has written it: then POST .../text.
    text: str | None = None
    recipients: list[str]
    proposal_id: int | None = None
    keys: list[str] = []
    # welcome: also invite the member to the COMMONS room, and keep trying for longer.
    invite_to: str | None = None
    max_tries: int | None = None


class Notifications(BaseModel):
    items: list[Notification]


@router.get("/notifications")
async def notifications(request: Request, db: DB, _: ServiceToken) -> Notifications:
    """Internal (service token): private messages the bot still has to send."""
    tz = ZoneInfo(request.app.state.settings.timezone)
    items = outbox.pending(db, now=utcnow(), tz=tz)
    db.commit()  # messages with nothing left to say are marked as sent
    return Notifications(items=[Notification(**item) for item in items])


class Text(BaseModel):
    text: str | None
    # Nothing left to say (e.g. the vote ended): nothing to send, nothing to confirm.
    done: bool = False


@router.post("/notifications/{notification_id}/text")
async def notification_text(
    notification_id: Annotated[int, Path(ge=1)],
    request: Request,
    db: DB,
    _: ServiceToken,
) -> Text:
    """Internal (service token): COMMONS writes this private message, as the next turn
    of the member's private chat.

    `text` is None while the model can't write it; the bot asks again later.
    """
    text, done = await outbox.write(
        db,
        request.app.state.assistant,
        notification_id,
        now=utcnow(),
        tz=ZoneInfo(request.app.state.settings.timezone),
    )
    return Text(text=text, done=done)


@router.post("/notifications/{notification_id}/delivered")
def notification_delivered(
    notification_id: Annotated[int, Path(ge=1)], db: DB, _: ServiceToken
) -> dict[str, bool]:
    """Internal (service token): the bot has finished sending this message."""
    if not outbox.mark_delivered(db, notification_id, utcnow()):
        raise HTTPException(status_code=404, detail="unknown notification")
    db.commit()
    return {"ok": True}


RoomId = Annotated[str, Field(min_length=2, max_length=255, pattern=r"^![^\s]+$")]
EventId = Annotated[str, Field(min_length=2, max_length=255, pattern=r"^\$[^\s]+$")]


class Shown(BaseModel):
    room_id: RoomId
    event_id: EventId


@router.post("/notifications/{notification_id}/shown")
def notification_shown(
    notification_id: Annotated[int, Path(ge=1)], body: Shown, db: DB, _: ServiceToken
) -> dict[str, bool]:
    """Internal (service token): which chat message shows this one, so taps on it count."""
    if community_room.is_shared_room(db, body.room_id):
        raise HTTPException(status_code=400, detail="the community room is not a private chat")
    if not taps.shown(db, notification_id, body.room_id, body.event_id):
        raise HTTPException(status_code=404, detail="unknown notification")
    db.commit()
    return {"ok": True}


class Tap(BaseModel):
    sender: str = Field(max_length=255, pattern=USER_ID_RE.pattern)
    room_id: RoomId
    event_id: EventId
    key: str = Field(min_length=1, max_length=16)


@router.post("/taps")
def tap(body: Tap, request: Request, db: DB, _: ServiceToken) -> dict[str, str | None]:
    """Internal (service token): an emoji tapped under a message, as whoever tapped it.

    A tap that answers nothing gets the reply null; a refusal comes back as the reply
    to post.
    """
    state = request.app.state
    message = taps.tapped_message(db, body.event_id)
    if message is None:
        return {"reply": None}
    member = members.ensure_member(db, body.sender, state.settings.matrix_server_name)
    if member is None or not member.is_active:
        return {"reply": en.TAP_NOT_A_MEMBER}
    db.commit()  # keep a membership that was just created
    if not state.tap_limit.allow(body.sender):
        return {"reply": en.TAP_RATE_LIMITED}
    reply = taps.tap(
        db,
        member,
        message,
        body.key,
        room_id=body.room_id,
        signer=state.log_signer,
        now=utcnow(),
        tz=ZoneInfo(state.settings.timezone),
    )
    return {"reply": reply}


@router.get("/events")
async def events_stream(
    request: Request,
    _: ServiceToken,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    feed_scope: Annotated[str | None, Header(alias="X-Commons-Feed-Scope", max_length=64)] = None,
) -> StreamingResponse:
    """Internal (service token): the COMMONS room's lines as Server-Sent Events.

    `Last-Event-ID` replays what the bot missed while it was away, if it was
    reading this database's feed (`X-Commons-Feed-Scope`).
    """
    state = request.app.state
    body = stream.stream(
        state.event_hub,
        state.sessionmaker,
        state.assistant,
        stream.parse_last_id(last_event_id),
        state.settings.events_stream_seconds,
        feed_scope,
    )
    return StreamingResponse(
        body,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


class BackupFailed(BaseModel):
    reason: Literal[backup_alert.REASONS]  # type: ignore[valid-type]


@router.post("/backup-failed")
async def backup_failed(body: BackupFailed, db: DB, _: ServiceToken) -> dict[str, int]:
    """Internal (service token): the host's nightly backup failed; tell every admin."""
    admins = backup_alert.notify_failed(db, body.reason)
    db.commit()
    return {"admins": admins}
