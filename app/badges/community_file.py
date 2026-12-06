"""The `badges:` section of community.yaml: the badge rules.

Seeded into `badge_rule` on the first start; `set-badges` on the admin command
line makes the active rules the file's again later.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import AfterValidator, BeforeValidator, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.badges.impact import BadgeCounter
from app.badges.models import BadgeRule
from app.base import decision_log
from app.base.community import Description, FileSection, Name, Slug, Strict, unique_slugs
from app.base.models import utcnow

# Files written before rentals had their name count "bookings_honoured".
OLD_COUNTERS = {"bookings_honoured": "rentals_honoured"}


def _current_counter(v: Any) -> Any:
    return OLD_COUNTERS.get(v, v) if isinstance(v, str) else v


class BadgeRuleSpec(Strict):
    count: Annotated[BadgeCounter, BeforeValidator(_current_counter)]
    min: Annotated[int, Field(ge=1)]


class Badge(Strict):
    slug: Slug
    name: Name
    description: Description = ""
    rule: BadgeRuleSpec


def _seed(db: Session, config: Any) -> dict[str, Any]:
    logged = []
    for position, badge in enumerate(config.badges):
        value = badge.model_dump(mode="json")
        db.add(
            BadgeRule(
                slug=badge.slug,
                name=badge.name,
                description=badge.description,
                rule_json=value["rule"],
                position=position,
            )
        )
        logged.append(value)
    return {"badges": logged}


def _badge_values(rules: list[BadgeRule]) -> list[dict[str, Any]]:
    return [
        {"slug": r.slug, "name": r.name, "description": r.description, "rule": r.rule_json}
        for r in rules
    ]


def replace(db: Session, config: Any, signer: decision_log.Signer) -> bool:
    """Make the active badge rules the file's (admin command line); False if unchanged.

    A rule with a known slug is updated (and restored if it was archived), a new
    one is added, and one missing from the file is archived, never deleted:
    badges members earned stay theirs, also when a rule gets stricter. Logged as
    `config.changed` with the old and the new rules (caller commits).
    """
    rules = list(db.scalars(select(BadgeRule).order_by(BadgeRule.position, BadgeRule.id)))
    old = _badge_values([r for r in rules if r.archived_at is None])
    by_slug = {r.slug: r for r in rules}
    now = utcnow()
    for position, badge in enumerate(config.badges):
        rule = by_slug.pop(badge.slug, None)
        if rule is None:
            rule = BadgeRule(slug=badge.slug)
            db.add(rule)
        rule.name = badge.name
        rule.description = badge.description
        rule.rule_json = badge.rule.model_dump(mode="json")
        rule.position = position
        rule.archived_at = None
    for rule in by_slug.values():
        if rule.archived_at is None:
            rule.archived_at = now
    db.flush()
    active = db.scalars(
        select(BadgeRule).where(BadgeRule.archived_at.is_(None)).order_by(BadgeRule.position)
    )
    new = _badge_values(list(active))
    if old == new:
        return False
    decision_log.append(
        db, signer, "config.changed", {"key": "badges", "old": old, "new": new, "source": "cli"}
    )
    return True


SECTION = FileSection(
    fields={
        "badges": (
            Annotated[list[Badge], AfterValidator(unique_slugs)],
            Field(default_factory=list),
        )
    },
    seed=_seed,
    replace=replace,
)
