"""The one way to tell people something: queue a notification, and send it later.

A feature that wants someone told calls `queue` in the same transaction as the
change: who (a user, or nobody for the COMMONS room), what kind, what it is about,
and any fact that can't be read back later. The row exists exactly when the change
does, so a restart of the bot loses none. It is due at once, or when the
community's quiet hours end.

COMMONS' agent writes every message in its own words, when it goes out, after the
chat so far (app/base/assistant.py `write_message`); the text is kept, so a message
sent again says the same. Code only says what happened: each feature gives the
facts of its kinds under the part "messages" (kind -> builder). A builder gets the
row and returns {"facts": ..., plus what the bot needs}, `WAIT` to try again later,
or `DROP` when there is nothing left to say (the vote has ended). Private messages
go out over /internal/notifications and the bot confirms each one; room lines go
out over /internal/events (app/notifications/feed.py).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time, timedelta
from typing import Any, Protocol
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


Block = list[str]


class Writer(Protocol):
    """COMMONS' agent (app/base/assistant.py)."""

    async def write_message(
        self,
        db: Session,
        facts: str,
        *,
        member: User | None,
        history: list[dict[str, str]] | None = None,
    ) -> str | None: ...


def facts_text(blocks: list[Block]) -> str:
    """Facts for the agent: lines in blocks, empty ones left out."""
    used = [[line for line in block if line] for block in blocks]
    return "\n\n".join("\n".join(block) for block in used if block)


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
    return {
        "facts": en.WELCOME_FACTS.format(name=display_name(n.user)),
        "invite_to": community_room.current(db),
        "max_tries": WELCOME_WAIT_TRIES,
    }


BACKUP_FAILED = "backup.failed"


def _backup_failed(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    reason = n.details.get("reason", "other")
    reason_text = en.BACKUP_FAILED_REASONS.get(reason, en.BACKUP_FAILED_REASONS["other"])
    return {"facts": en.BACKUP_FAILED.format(reason=reason_text)}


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


def _made(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any] | None:
    """What the feature says about `n` now; DROP marks it as sent (the caller commits)."""
    maker = builders(db).get(n.kind)
    member = n.user
    wanted = member is not None and member.is_active and not _switched_off(db, n)
    made = maker(db, n, now, tz) if maker is not None and wanted else DROP
    if made is not WAIT and (made is DROP or not made.get("facts")):
        n.sent_at = now
        return DROP
    return made


def pending(db: Session, *, now: datetime, tz: ZoneInfo) -> list[dict[str, Any]]:
    """Private messages ready for the bot, oldest first, with their text once written.
    Ones with nothing left to say, or of a kind their user switched off, are marked as
    sent (the caller commits)."""
    ready: list[dict[str, Any]] = []
    for n in due(db, now):
        made = _made(db, n, now, tz)
        if made is WAIT or made is DROP:
            continue
        extras = {k: v for k, v in made.items() if k != "facts"}
        ready.append(
            {
                "id": n.id,
                "recipients": [n.user.matrix_user_id],
                "proposal_id": None,
                "keys": [],
                **extras,
                "text": n.details.get("text"),
            }
        )
        if len(ready) >= MAX_PENDING:
            break
    return ready


async def write(
    db: Session,
    writer: Writer,
    notification_id: int,
    history: list[dict[str, str]],
    *,
    now: datetime,
    tz: ZoneInfo,
) -> tuple[str | None, bool]:
    """The private message's text, written by the agent the first time: (text, done).

    done: there is nothing left to say (the vote ended meanwhile); None text and not
    done: not now, ask again later.
    """
    n = db.get(Notification, notification_id)
    if n is None or n.user_id is None or n.sent_at is not None:
        return None, True
    if n.details.get("text"):
        return n.details["text"], False
    made = _made(db, n, now, tz)
    if made is DROP:
        db.commit()
        return None, True
    if made is WAIT:
        return None, False
    member, facts = n.user, made["facts"]
    db.commit()  # no open transaction while the model is thinking
    text = await writer.write_message(db, facts, member=member, history=history)
    if text is None:
        return None, False
    n = db.get(Notification, notification_id)
    n.details = {**n.details, "text": text}
    db.commit()
    return text, False


def mark_delivered(db: Session, notification_id: int, now: datetime) -> bool:
    n = db.get(Notification, notification_id)
    if n is None or n.user_id is None:
        return False
    if n.sent_at is None:
        n.sent_at = now
    return True
