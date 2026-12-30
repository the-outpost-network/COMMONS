"""What a role may do with events (app/base/permissions.py).

Changing and cancelling one's own event need no right of their own: they belong to
the host.
"""

from __future__ import annotations

from app.base.permissions import GOVERNING, MEMBERS, Permission

CREATE_EVENTS = "create_events"
ANSWER_EVENTS = "answer_events"
MANAGE_EVENTS = "manage_events"

PERMISSIONS = (
    Permission(CREATE_EVENTS, "Create an event, and change or cancel one's own.", MEMBERS),
    Permission(ANSWER_EVENTS, "Be invited to events, and answer yes, maybe or no.", MEMBERS),
    Permission(MANAGE_EVENTS, "Change or cancel any event.", GOVERNING),
)
