"""Whoever logged an entry hears when someone else (an admin) corrected or undid it.

Queued by `ledger.correct_entry` (`app.notifications.outbox`). The facts are the
same words as the room's line about it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.i18n import en
from app.notifications.models import Notification
from app.notifications.outbox import DROP
from app.resources import ledger
from app.resources.feed_lines import correction_text
from app.resources.models import ResourceEntry


def corrected(db: Session, n: Notification, now: datetime, tz: ZoneInfo) -> dict[str, Any]:
    row = db.get(ResourceEntry, n.subject_id)
    if row is None or row.corrects is None:
        return DROP
    return {"facts": en.LEDGER_YOURS_CORRECTED_FACTS.format(what=correction_text(db, row))}


MESSAGES = {ledger.YOURS_CORRECTED: corrected}
