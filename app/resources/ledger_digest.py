"""The daily seal over the ledger.

Ledger entries are too many for the decision log's chain, so once a day a
`ledger.digest` entry seals the previous day's entries: their count, first and
last id, and the SHA-256 of their canonical JSON (`DIGEST_FIELDS`, oldest first).
Days without entries get a digest too, so a day can't quietly gain entries later.
`app/base/anchors.py` writes it, and catches up missed days, oldest first.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.base import decision_log
from app.base.anchors import DailySeal, day_bounds
from app.resources.models import ResourceEntry

DIGEST = "ledger.digest"
# Digest field -> entry column, where the column was renamed after digests were
# signed: the name in the digest stays, so earlier days still verify.
COLUMNS = {"member_id": "user_id"}

# What a digest covers, per entry. Changing it changes every later digest: add a
# new field only together with a `version` bump in the payload.
DIGEST_FIELDS = (
    "id",
    "category_id",
    "member_id",
    "channel",
    "entry_type",
    "amount",
    "note",
    "occurred_at",
    "created_at",
    "edited_at",
    "corrects_id",
    "void",
)
DIGEST_VERSION = 1


def _ts(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(UTC).isoformat()


def entry_record(e: ResourceEntry) -> dict[str, Any]:
    """One entry as the digest hashes it: exactly `DIGEST_FIELDS`."""
    record = {name: getattr(e, COLUMNS.get(name, name)) for name in DIGEST_FIELDS}
    for name in ("occurred_at", "created_at", "edited_at"):
        record[name] = _ts(record[name])
    return record


def digest_payload(db: Session, day: date, tz: ZoneInfo) -> dict[str, Any]:
    """The seal over the entries written on `day` (community time), oldest first."""
    start, end = day_bounds(day, tz)
    entries = db.scalars(
        select(ResourceEntry)
        .where(ResourceEntry.created_at >= start, ResourceEntry.created_at < end)
        .order_by(ResourceEntry.id)
    ).all()
    records = [entry_record(e) for e in entries]
    return {
        "day": day.isoformat(),
        "timezone": tz.key,
        "entries": len(records),
        "first_id": records[0]["id"] if records else None,
        "last_id": records[-1]["id"] if records else None,
        "sha256": hashlib.sha256(decision_log.canonical(records)).hexdigest(),
        "fields": list(DIGEST_FIELDS),
        "version": DIGEST_VERSION,
    }


def first_entry_day(db: Session, tz: ZoneInfo) -> date | None:
    first = db.scalar(select(ResourceEntry.created_at).order_by(ResourceEntry.id).limit(1))
    return None if first is None else first.astimezone(tz).date()


SEAL = DailySeal(DIGEST, digest_payload, first_entry_day)
