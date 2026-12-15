"""What a member gave: their contributions and participation badges.

Private to the member: every function here takes the member it is about, and
the routes and the chat only ever pass the signed-in sender. Admins get no
per-member view (aggregate participation only, not built yet).

The contributions themselves come from the features (app/base/contributions.py):
each adds a section of the page, a line of the chat answer, its export rows and
the counters badges can use.

Badges reward taking part, never using more. A badge rule
(`badge_rule.rule_json`, seeded from community.yaml) is
`{"count": <counter>, "min": <n>}`. The counter names are in `COUNTERS`, the
only names community.yaml accepts (`BadgeCounter`):

- `ledger_entries`, `ledger_days_in_a_row`: Resources (app/resources/contributions.py).
- `rentals_honoured`: rentals that took place, Rentals (app/rentals/contributions.py).
- `votes`: not counted yet.

A counter no installed feature counts shows as "not counted yet" and is never
awarded. Counters read the record whether their feature is on or off: a badge
earned is earned.

A counter returns the moments its value went up, so the badge for "min: n"
was earned at the n-th moment. `sync` writes earned badges into `member_badge`
with that moment, whenever it runs (page view, chat question): the date is
when it was really earned, not when somebody looked. A badge once earned stays,
even if an entry is undone later or the rule is archived.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, get_args
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.badges.models import BadgeRule, MemberBadge
from app.base import chat_memory, community, features
from app.base.contributions import Section
from app.base.models import User, utcnow
from app.i18n import en

# Never resource use: badges reward taking part, not consuming more.
BadgeCounter = Literal["ledger_entries", "ledger_days_in_a_row", "rentals_honoured", "votes"]
COUNTERS = get_args(BadgeCounter)

Counter = Callable[[Session, User, ZoneInfo, datetime], list[datetime]]


def _counters() -> dict[str, Counter]:
    found: dict[str, Counter] = {}
    for counters in features.all_parts("badge_counters"):
        found.update(counters)
    return found


# --- badges --------------------------------------------------------------------


@dataclass(frozen=True)
class BadgeView:
    rule: BadgeRule
    counter: str
    target: int
    value: int  # progress, capped at target
    counted: bool  # False: the counter isn't available yet
    earned_at: datetime | None

    @property
    def earned(self) -> bool:
        return self.earned_at is not None


def _rule(rule: BadgeRule) -> tuple[str, int] | None:
    data = rule.rule_json if isinstance(rule.rule_json, dict) else {}
    counter, target = data.get("count"), data.get("min")
    if counter not in COUNTERS or isinstance(target, bool) or not isinstance(target, int):
        return None
    return counter, max(1, target)


def sync(db: Session, member: User, now: datetime | None = None) -> list[BadgeView]:
    """Award the badges `member` has reached and return all of theirs, in order.

    Active rules plus archived ones the member already earned. Idempotent and
    safe if two requests run at once (the insert ignores a row that exists).
    The caller commits.
    """
    now = now or utcnow()
    tz = community.timezone(db)
    earned = {
        mb.badge_rule_id: mb.awarded_at
        for mb in db.scalars(select(MemberBadge).where(MemberBadge.user_id == member.id))
    }
    rules = db.scalars(select(BadgeRule).order_by(BadgeRule.position, BadgeRule.id)).all()
    counters = _counters()
    cache: dict[str, list[datetime]] = {}
    views: list[BadgeView] = []
    for rule in rules:
        if rule.archived_at is not None and rule.id not in earned:
            continue
        parsed = _rule(rule)
        if parsed is None:
            continue
        counter, target = parsed
        count = counters.get(counter)
        if count is None:
            views.append(BadgeView(rule, counter, target, 0, False, earned.get(rule.id)))
            continue
        if counter not in cache:
            cache[counter] = count(db, member, tz, now)
        moments = cache[counter]
        earned_at = earned.get(rule.id)
        if earned_at is None and rule.archived_at is None and len(moments) >= target:
            earned_at = moments[target - 1]
            db.execute(
                insert(MemberBadge)
                .values(user_id=member.id, badge_rule_id=rule.id, awarded_at=earned_at)
                .on_conflict_do_nothing()
            )
        views.append(BadgeView(rule, counter, target, min(len(moments), target), True, earned_at))
    db.flush()
    return views


# --- the summary ---------------------------------------------------------------


@dataclass(frozen=True)
class Summary:
    sections: list[Section]
    badges: list[BadgeView]


def summary(db: Session, member: User, now: datetime | None = None) -> Summary:
    """Everything the contribution page and the chat show (also awards badges; caller commits)."""
    now = now or utcnow()
    sections = [section(db, member, now) for section in features.parts(db, "contributions")]
    return Summary(sections, sync(db, member, now))


def chat_answer(db: Session, member: User, page_url: str) -> str:
    """The chat's answer to "what did I contribute?" (also awards badges; caller commits)."""
    data = summary(db, member)
    badges = []
    for b in data.badges:
        if b.earned:
            badges.append(en.CHAT_ME_BADGE_EARNED.format(name=b.rule.name))
        elif not b.counted:
            badges.append(en.CHAT_ME_BADGE_NOT_COUNTED.format(name=b.rule.name))
        else:
            line = en.CHAT_ME_BADGE_PROGRESS
            badges.append(line.format(name=b.rule.name, value=b.value, target=b.target))
    head = "; ".join(s.chat for s in data.sections)
    return en.CHAT_ME.format(
        contributions=head + ".\n" if head else "",
        badges=", ".join(badges) or en.CHAT_ME_NO_BADGES,
        url=page_url,
    )


# --- export --------------------------------------------------------------------


def _iso(t: datetime | None) -> str | None:
    return None if t is None else t.isoformat()


def export(db: Session, member: User) -> dict[str, Any]:
    """All of the member's own data COMMONS holds, as JSON. Nobody else's."""
    badges = db.execute(
        select(BadgeRule.slug, BadgeRule.name, MemberBadge.awarded_at)
        .join(MemberBadge, MemberBadge.badge_rule_id == BadgeRule.id)
        .where(MemberBadge.user_id == member.id)
        .order_by(MemberBadge.awarded_at)
    )
    data: dict[str, Any] = {
        "exported_at": _iso(utcnow()),
        "member": {
            "matrix_user_id": member.matrix_user_id,
            "display_name": member.display_name,
            "roles": sorted(member.role_names),
            "created_at": _iso(member.created_at),
        },
    }
    for rows in features.all_parts("member_export"):
        data.update(rows(db, member))
    data["chat_with_commons"] = chat_memory.export(db, member)
    data["badges"] = [
        {"slug": slug, "name": name, "awarded_at": _iso(at)} for slug, name, at in badges
    ]
    return data
