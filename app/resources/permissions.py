"""What a role may do with the ledger and the resources (app/base/permissions.py)."""

from __future__ import annotations

from app.base.permissions import ADMINS, ALL_ROLES, Permission

LOG = "log"
FIX_OTHERS_ENTRIES = "fix_others_entries"
MANAGE_RESOURCES = "manage_resources"

PERMISSIONS = (
    Permission(
        LOG, "Log what was used, added or read, and fix or undo their own entries.", ALL_ROLES
    ),
    Permission(FIX_OTHERS_ENTRIES, "Fix or undo someone else's ledger entry.", ADMINS),
    Permission(MANAGE_RESOURCES, "Add, change, archive and delete resources.", ADMINS),
)
