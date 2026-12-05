"""Badges: thanks for contributions."""

from __future__ import annotations

from app.badges import community_file, impact, impact_page
from app.base.features import Feature, NavLink
from app.i18n import en

FEATURE = Feature(
    name="badges",
    routers=(impact_page.router,),
    nav=(NavLink("/me", en.ME_NAV, "me", 50),),
    parts={
        "my_contributions": impact.chat_answer,
        "community_yaml": community_file.SECTION,
    },
)
