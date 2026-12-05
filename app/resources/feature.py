"""Resources: keeping track of water, firewood, power."""

from __future__ import annotations

from app.base.features import Feature, NavLink
from app.i18n import en
from app.resources import admin_history, admin_resources, board, feed_lines

FEATURE = Feature(
    name="resources",
    routers=(board.router, admin_resources.router, admin_history.router),
    nav=(NavLink("/", en.NAV_BOARD, "board", 10),),
    settings=(NavLink("/admin/resources", en.RESOURCES_TAB, "resources", 10),),
    home=board.page,
    parts={
        "feed_lines": feed_lines.LINES,
        "feed_follow_ups": feed_lines.level_alerts,
        "room_topic": feed_lines.topic,
    },
)
