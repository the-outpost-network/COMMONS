"""The one way to tell people something: queue a notification, and send it later.

A feature that wants someone told calls `queue` in the same transaction as the
change: who (a user, or nobody for the COMMONS room), what kind, what it is about,
and any fact that can't be read back later. The row exists exactly when the change
does, so a restart of the bot loses none. It is due at once, or when the
community's quiet hours end.

The text is written when the message goes out. Each feature says how its kinds
read under the part "messages" (kind -> builder). A builder gets the row and
returns what the bot needs, `WAIT` to try again later, or `DROP` when there is
nothing left to say (the vote has ended, the member left). Private messages go
out over /internal/notifications and the bot confirms each one; room lines go
out over /internal/events (app/notifications/feed.py).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time, timedelta
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import community, community_room, features
from app.base.models import User, utcnow
from app.i18n import en
from app.notifications.models import Notification, NotificationPreference

MAX_PENDING = 200
MAX_AGE = timedelta(days=3)  # older unsent private messages are no longer news
NAME = "notifications"
CHANNEL = "matrix"
QUIET_HOURS = ("22:00", "08:00")
WAIT = None
DROP: dict[str, Any] = {}

Builder = Callable[[Session, Notification, datetime, ZoneInfo], dict[str, Any] | None]


class Bold(str):
    """A line shown in bold where the chat app supports it."""


Block = list[str]


def render(blocks: list[Block]) -> tuple[str, str]:
    """Plain text and escaped HTML of the same message; all values are escaped here."""
    used = [[line for line in block if line] for block in blocks]
    used = [block for block in used if block]
    text = "\n\n".join("\n".join(block) for block in used)
    parts = []
    for block in used:
        lines = [
            f"<strong>{escape(line)}</strong>" if isinstance(line, Bold) else escape(line)
            for line in block
        ]
        parts.append("<p>" + "<br>".join(lines) + "</p>")
    return text, "".join(parts)


def display_name(member: User | None) -> str:
    if member is None:
        return en.FEED_SOMEONE
    return member.display_name or member.matrix_user_id.removeprefix("@").split(":", 1)[0]


# --- when --------------------------------------------------------------------------


def _hhmm(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))


def quiet_hours(db: Session) -> tuple[str, str]:
    """The community's quiet hours (the Rentals setting while it is the only one)."""
    for hours in features.all_parts("quiet_hours"):
        return hours(db)
    return QUIET_HOURS


def is_quiet(now: datetime, hours: tuple[str, str], tz: ZoneInfo) -> bool:
    """Whether `now` is in the quiet hours (e.g. 22:00 to 08:00)."""
    t = now.astimezone(tz).time()
    start, end = _hhmm(hours[0]), _hhmm(hours[1])
    if start == end:
        return False
    if start < end:
        return start <= t < end
    return t >= start or t < end


def send_time(db: Session, now: datetime) -> datetime:
    """`now`, or when the quiet hours around it end."""
    tz = community.timezone(db)
    hours = quiet_hours(db)
    if not is_quiet(now, hours, tz):
        return now
    local = now.astimezone(tz)
    end = datetime.combine(local.date(), _hhmm(hours[1]), tz)
    if end <= local:
        end = datetime.combine(local.date() + timedelta(days=1), _hhmm(hours[1]), tz)
    return end.astimezone(now.tzinfo)


# --- queueing ----------------------------------------------------------------------


def queue(
    db: Session,
    kind: str,
    *,
    user: User | int | None = None,
    subject: tuple[str, int] | None = None,
    details: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> Notification:
    """Add one message to send; the caller commits. No user: the COMMONS room."""
    now = now or utcnow()
    user_id = user.id if isinstance(user, User) else user
    n = Notification(
        user_id=user_id,
        kind=kind,
        subject_kind=subject[0] if subject else None,
        subject_id=subject[1] if subject else None,
        details=details or {},
        send_at=send_time(db, now),
        created_at=now,
    )
    db.add(n)
    db.flush()
    return n


def exists(
    db: Session,
    kind: str,
    *,
    user_id: int | None = None,
    subject: tuple[str, int] | None = None,
) -> bool:
    q = select(Notification.id).where(Notification.kind == kind)
    if user_id is not None:
        q = q.where(Notification.user_id == user_id)
    if subject is not None:
        q = q.where(Notification.subject_kind == subject[0], Notification.subject_id == subject[1])
    return db.scalar(q.limit(1)) is not None


WELCOME = "welcome"
WELCOME_WAIT_TRIES = 3 * 24 * 60 * 4  # the bot keeps waiting for the invite to be accepted


def queue_welcome(db: Session, member: User) -> None:
    """Ask the bot to open a private chat with a new member and say hello (once)."""
    if not exists(db, WELCOME, user_id=member.id):
        queue(db, WELCOME, user=member, subject=("user", member.id))


def _welcome(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    """A new member's first private message, and an invite to the COMMONS room."""
    text, html = render(
        [
            [Bold(en.WELCOME_HEAD.format(name=display_name(n.user))), en.WELCOME_INTRO],
            [Bold(en.WELCOME_WHAT), *en.WELCOME_LINES],
            [en.WELCOME_VOTES],
            [en.WELCOME_HELP],
        ]
    )
    return {
        "text": text,
        "html": html,
        "invite_to": community_room.current(db),
        "max_tries": WELCOME_WAIT_TRIES,
    }


BACKUP_FAILED = "backup.failed"


def _backup_failed(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    reason = n.details.get("reason", "other")
    reason_text = en.BACKUP_FAILED_REASONS.get(reason, en.BACKUP_FAILED_REASONS["other"])
    text, html = render([[en.BACKUP_FAILED.format(reason=reason_text)]])
    return {"text": text, "html": html}


OWN_MESSAGES: dict[str, Builder] = {WELCOME: _welcome, BACKUP_FAILED: _backup_failed}


def builders(db: Session) -> dict[str, Builder]:
    out = dict(OWN_MESSAGES)
    for more in features.parts(db, "messages"):
        out.update(more)
    return out


# --- sending private messages ------------------------------------------------------


def _switched_off(db: Session, n: Notification) -> bool:
    pref = db.get(NotificationPreference, (n.user_id, n.kind, CHANNEL))
    return pref is not None and not pref.enabled


def due(db: Session, now: datetime) -> list[Notification]:
    """Private messages that are due and still news, oldest first."""
    return list(
        db.scalars(
            select(Notification)
            .where(
                Notification.user_id.is_not(None),
                Notification.sent_at.is_(None),
                Notification.send_at <= now,
                Notification.send_at >= now - MAX_AGE,
            )
            .order_by(Notification.id)
        )
    )


def pending(db: Session, *, now: datetime, tz: ZoneInfo) -> list[dict[str, Any]]:
    """Private messages ready for the bot, oldest first. Ones with nothing left to say,
    or of a kind their user switched off, are marked as sent (the caller commits)."""
    build = builders(db)
    ready: list[dict[str, Any]] = []
    for n in due(db, now):
        member = n.user
        maker = build.get(n.kind)
        wanted = member is not None and member.is_active and not _switched_off(db, n)
        made = maker(db, n, now, tz) if maker is not None and wanted else DROP
        if made is WAIT:
            continue
        if made is DROP or not made:
            n.sent_at = now
            continue
        ready.append(
            {
                "id": n.id,
                "recipients": [member.matrix_user_id],
                "proposal_id": None,
                "keys": [],
                **made,
            }
        )
        if len(ready) >= MAX_PENDING:
            break
    return ready


def mark_delivered(db: Session, notification_id: int, now: datetime) -> bool:
    n = db.get(Notification, notification_id)
    if n is None or n.user_id is None:
        return False
    if n.sent_at is None:
        n.sent_at = now
    return True
