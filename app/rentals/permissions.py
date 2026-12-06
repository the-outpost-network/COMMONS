"""What a role may do with rentals and rentable things (app/base/permissions.py)."""

from __future__ import annotations

from app.base.permissions import ADMINS, ALL_ROLES, Permission

RENT = "rent"
CHANGE_OTHERS_RENTALS = "change_others_rentals"
MANAGE_RENTABLES = "manage_rentables"

PERMISSIONS = (
    Permission(
        RENT, "Rent spaces, vehicles and tools, and change or end their own rentals.", ALL_ROLES
    ),
    Permission(CHANGE_OTHERS_RENTALS, "Change, return or cancel someone else's rental.", ADMINS),
    Permission(MANAGE_RENTABLES, "Add, change, archive and delete rentable things.", ADMINS),
)
