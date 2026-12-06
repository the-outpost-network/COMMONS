"""What a role may do. Each right is one word, stored in `role_permission`.

The Base's own rights are here; each feature adds its own (its `permissions` part).
Code asks `user.may(permission)`, never for a role's name, so an admin can change
what each role may do without changing code. Which roles have a right at the start
is `starts_with`; the migration that created the roles wrote exactly that.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.base import features
from app.base.models import ADMIN, BOARD, MEMBER, VISITOR


@dataclass(frozen=True)
class Permission:
    name: str
    # One plain line for admins: what someone with this right may do.
    does: str
    starts_with: frozenset[str]


MANAGE_MEMBERS = "manage_members"
MANAGE_SETTINGS = "manage_settings"

ALL_ROLES = frozenset({MEMBER, BOARD, ADMIN, VISITOR})
MEMBERS = frozenset({MEMBER, BOARD, ADMIN})
GOVERNING = frozenset({BOARD, ADMIN})
ADMINS = frozenset({ADMIN})

BASE = (
    Permission(
        MANAGE_MEMBERS,
        "Invite people, give and take roles, deactivate and delete accounts.",
        ADMINS,
    ),
    Permission(MANAGE_SETTINGS, "Change the community's settings and its chat room.", ADMINS),
)


def catalogue() -> dict[str, Permission]:
    """Every right the Base and the installed features know, by name."""
    found = [*BASE, *(p for part in features.all_parts("permissions") for p in part)]
    return {p.name: p for p in found}
