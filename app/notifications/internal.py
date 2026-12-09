"""The bot's side of Notifications: /internal/notifications, /internal/events.

Like every /internal route, only reachable on the internal Docker network and only
with the service token.
"""

from __future__ import annotations

from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Header, HTTPException, Path, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.base import features
from app.base.auth import DB
from app.base.internal import ServiceToken
from app.base.models import utcnow
from app.notifications import backup_alert, outbox, stream

router = APIRouter(prefix="/internal")


class Notification(BaseModel):
    id: int
    text: str
    html: str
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
    now = utcnow()
    for prepare in features.parts(db, "outbox_prepare"):
        await prepare(db, request.app.state.llm, now, tz)
    items = outbox.pending(db, now=now, tz=tz)
    db.commit()  # messages with nothing left to say are marked as sent
    return Notifications(items=[Notification(**item) for item in items])


@router.post("/notifications/{notification_id}/delivered")
def notification_delivered(
    notification_id: Annotated[int, Path(ge=1)], db: DB, _: ServiceToken
) -> dict[str, bool]:
    """Internal (service token): the bot has finished sending this message."""
    if not outbox.mark_delivered(db, notification_id, utcnow()):
        raise HTTPException(status_code=404, detail="unknown notification")
    db.commit()
    return {"ok": True}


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
