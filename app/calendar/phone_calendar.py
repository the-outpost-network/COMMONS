"""Phone calendar: a member's secret ICS link and the file behind it.

Each member can have one link at a time, e.g.
`/calendar/ics/<token>.ics` on the box. The token is the only
permission (calendar apps can't sign in), so it is long and random, only its
SHA-256 is stored, the app's access log never shows it (`redact_access_log`),
and the link stops working the moment it is revoked, replaced or the member is
deactivated. The box is only reachable on the LAN/VPN, so the link only works
for phones that are.

The feed holds only the member's own rentals, and what the other features add for them
(their `calendar` part), such as their own stays and the events they are invited to;
choosing what it shows is a later setting. It is written by hand (RFC 5545) instead of
with a library: a few lines of escaping and folding, tested, and no new dependency.
"""

from __future__ import annotations

import logging
import re
import secrets
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import community, features
from app.base.auth import hash_token
from app.base.features import AllDayEntry, TimedEntry
from app.base.models import User, utcnow
from app.calendar.models import CalendarToken
from app.i18n import en
from app.rentals.models import Rental

# How far back the feed goes; everything ahead is included.
PAST = timedelta(days=30)
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,100}$")


# --- the link --------------------------------------------------------------------


def active(db: Session, member: User) -> CalendarToken | None:
    return db.scalar(
        select(CalendarToken).where(
            CalendarToken.user_id == member.id, CalendarToken.revoked_at.is_(None)
        )
    )


def revoke(db: Session, member: User, *, now: datetime | None = None) -> bool:
    """Stop the member's link working. True if there was one."""
    token = active(db, member)
    if token is None:
        return False
    token.revoked_at = now or utcnow()
    db.flush()
    return True


def create(db: Session, member: User, *, now: datetime | None = None) -> str:
    """A new link for `member`; the old one stops working. Returns the raw token (shown once)."""
    if not member.is_active:
        raise ValueError("deactivated members get no calendar link")
    now = now or utcnow()
    revoke(db, member, now=now)
    raw = secrets.token_urlsafe(32)
    db.add(CalendarToken(user_id=member.id, token_hash=hash_token(raw), created_at=now))
    db.flush()
    return raw


def member_for(db: Session, raw: str) -> User | None:
    """The active member whose active link this is, or None."""
    if not TOKEN_RE.match(raw):
        return None
    token = db.scalar(
        select(CalendarToken).where(
            CalendarToken.token_hash == hash_token(raw), CalendarToken.revoked_at.is_(None)
        )
    )
    if token is None or not token.member.is_active:
        return None
    return token.member


# --- the file --------------------------------------------------------------------


def _escape(value: str) -> str:
    """TEXT escaping (RFC 5545 3.3.11)."""
    value = value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return value.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")


def _fold(line: str) -> str:
    """Lines longer than 75 octets continue on the next line after a space (3.1)."""
    out, current = [], b""
    for ch in line:
        b = ch.encode()
        if len(current) + len(b) > (75 if not out else 74):
            out.append(current.decode())
            current = b""
        current += b
    out.append(current.decode())
    return "\r\n ".join(out)


def _utc(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _day(d: date) -> str:
    return d.strftime("%Y%m%d")


def _entry(entry: AllDayEntry | TimedEntry, public_url: str, now: datetime) -> list[str]:
    host = public_url.split("://", 1)[-1].split("/", 1)[0]
    description = entry.description
    lines = ["BEGIN:VEVENT", f"UID:{entry.uid}@{host}", f"DTSTAMP:{_utc(now)}"]
    if entry.changed is not None:
        lines.append(f"LAST-MODIFIED:{_utc(entry.changed)}")
    if isinstance(entry, AllDayEntry):
        # DTEND is the day after the last one (RFC 5545 3.6.1).
        lines.append(f"DTSTART;VALUE=DATE:{_day(entry.first)}")
        lines.append(f"DTEND;VALUE=DATE:{_day(entry.last + timedelta(days=1))}")
        busy = False
    else:
        lines.append(f"DTSTART:{_utc(entry.starts)}")
        if entry.ends is not None:
            lines.append(f"DTEND:{_utc(entry.ends)}")
        busy = entry.busy
    if entry.link is not None:
        text, path = entry.link
        url = f"{public_url}{path}"
        description += f"\n{text}: {url}"
        lines.append(f"URL:{url}")
    lines.append(f"SUMMARY:{_escape(entry.summary)}")
    lines.append(f"DESCRIPTION:{_escape(description)}")
    if entry.location:
        lines.append(f"LOCATION:{_escape(entry.location)}")
    lines += [f"TRANSP:{'OPAQUE' if busy else 'TRANSPARENT'}", "END:VEVENT"]
    return lines


def rentals_for(db: Session, member: User, now: datetime) -> list[Rental]:
    """The member's rentals in the feed: not cancelled, ended 30 days ago or later."""
    q = select(Rental).where(
        Rental.user_id == member.id,
        Rental.cancelled_at.is_(None),
        Rental.blocks_until >= now - PAST,
    )
    return list(db.scalars(q.order_by(Rental.starts_at, Rental.id)))


def ics(db: Session, member: User, public_url: str, *, now: datetime | None = None) -> str:
    """The member's phone calendar as an iCalendar file."""
    now = now or utcnow()
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//COMMONS//Rentals//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape(en.ICS_CALENDAR_NAME)}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT15M",
        "X-PUBLISHED-TTL:PT15M",
    ]
    for b in rentals_for(db, member, now):
        thing = b.rentable
        summary = thing.name
        if b.destination:
            summary += en.ICS_GOING_TO.format(destination=b.destination)
        description = [b.note] if b.note else []
        description.append(en.ICS_RENTED_IN)
        entry = TimedEntry(
            # Kept from before rentals had their name: phones match events by UID.
            uid=f"booking-{b.id}",
            starts=b.starts_at,
            ends=b.blocks_until,
            summary=summary,
            description="\n".join(description),
            changed=b.updated_at or b.created_at,
            location=thing.location,
        )
        lines += _entry(entry, public_url, now)
    since = (now - PAST).astimezone(community.timezone(db)).date()
    for source in features.parts(db, "calendar"):
        for entry in source.phone(db, member, since):
            lines += _entry(entry, public_url, now)
    lines.append("END:VCALENDAR")
    return "".join(_fold(line) + "\r\n" for line in lines)


# --- logs ------------------------------------------------------------------------

_IN_PATH = re.compile(r"(/calendar/ics/)[^/?\s]+")


class _RedactToken(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                _IN_PATH.sub(r"\1[token].ics", a) if isinstance(a, str) else a for a in record.args
            )
        elif isinstance(record.msg, str):
            record.msg = _IN_PATH.sub(r"\1[token].ics", record.msg)
        return True


def redact_access_log() -> None:
    """Keep calendar tokens out of uvicorn's access log (secrets are never logged)."""
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _RedactToken) for f in logger.filters):
        logger.addFilter(_RedactToken())
