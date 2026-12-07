"""Bookings: who is on a property when, and where they sleep. For now the places to sleep."""

from __future__ import annotations

from app.base.features import Feature, NavLink
from app.base.permissions import MANAGE_SETTINGS
from app.bookings import admin_places
from app.i18n import en

FEATURE = Feature(
    name="bookings",
    routers=(admin_places.router,),
    settings=(NavLink("/admin/places", en.PLACES_TITLE, "places", 25, MANAGE_SETTINGS),),
)
