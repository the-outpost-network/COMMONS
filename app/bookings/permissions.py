"""What a role may do with bookings (app/base/permissions.py)."""

from __future__ import annotations

from app.base.permissions import ALL_ROLES, GOVERNING, Permission

BOOK = "book"
CONFIRM_BOOKINGS = "confirm_bookings"
BOOK_FOR_OTHERS = "book_for_others"

PERMISSIONS = (
    Permission(BOOK, "Book a stay and change or cancel their own bookings.", ALL_ROLES),
    Permission(CONFIRM_BOOKINGS, "Confirm or decline bookings.", GOVERNING),
    Permission(
        BOOK_FOR_OTHERS,
        "Book, change or cancel a stay for someone else or for people from outside.",
        GOVERNING,
    ),
)
