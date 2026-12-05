"""Badges' tables: badge rules and the badges members earned."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    ForeignKey,
    Integer,
    String,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.base.models import Base, UTCDateTime, utcnow


class BadgeRule(Base):
    """A participation badge: what it is called and the rule that earns it.

    Seeded from the `badges:` section of community.yaml (app/base/community.py);
    `rule_json` is `{"count": <counter>, "min": <n>}` with a counter from
    `app.badges.impact.COUNTERS`, all of which count taking part, never resource use.
    Archived, never deleted: badges already earned stay with their members.
    """

    __tablename__ = "badge_rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(60))
    description: Mapped[str] = mapped_column(String(500), default="")
    rule_json: Mapped[Any] = mapped_column(JSONB)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class MemberBadge(Base):
    """A badge a member earned; `awarded_at` is when they reached the rule, not when seen."""

    __tablename__ = "member_badge"

    member_id: Mapped[int] = mapped_column(ForeignKey("member.id"), primary_key=True)
    badge_rule_id: Mapped[int] = mapped_column(ForeignKey("badge_rule.id"), primary_key=True)
    awarded_at: Mapped[datetime] = mapped_column(UTCDateTime)
