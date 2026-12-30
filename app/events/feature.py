"""Events: what happens when and where, and who comes.

The event and its rules (events.py), the Events pages (event_page.py) and what
COMMONS tells people when an event they answered changes (messages.py).
"""

from __future__ import annotations

from app.base.features import Feature, NavLink
from app.events import event_page, events, messages, permissions
from app.i18n import en

FEATURE = Feature(
    name="events",
    routers=(event_page.router,),
    nav=(NavLink("/events", en.EVENTS_NAV, "events", 18),),
    parts={
        "board_sections": event_page.board_section,
        "permissions": permissions.PERMISSIONS,
        "member_export": events.export,
        "messages": messages.MESSAGES,
    },
)
