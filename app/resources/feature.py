"""Resources: keeping track of water, firewood, power."""

from __future__ import annotations

from app.base.features import Feature, NavLink
from app.i18n import en
from app.resources import (
    admin_history,
    admin_resources,
    board,
    categories,
    chat,
    community_file,
    contributions,
    entry_messages,
    feed_lines,
    ledger_digest,
    permissions,
    refills,
)

FEATURE = Feature(
    name="resources",
    routers=(board.router, admin_resources.router, admin_history.router),
    nav=(NavLink("/", en.NAV_BOARD, "board", 10),),
    settings=(
        NavLink(
            "/admin/resources", en.RESOURCES_TAB, "resources", 10, permissions.MANAGE_RESOURCES
        ),
    ),
    home=board.page,
    parts={
        "permissions": permissions.PERMISSIONS,
        "room_lines": feed_lines.LINES,
        "messages": entry_messages.MESSAGES,
        "feed_follow_ups": feed_lines.level_alerts,
        "room_topic": feed_lines.topic,
        "daily_seal": ledger_digest.SEAL,
        "contributions": contributions.section,
        "badge_counters": contributions.COUNTERS,
        "member_export": contributions.export,
        "community_yaml": community_file.SECTION,
        "chat": chat.CHAT,
        "resource_names": categories.names,
        "refills": refills.REFILLS,
    },
)
