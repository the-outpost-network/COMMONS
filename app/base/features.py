"""The features this COMMONS has, in the order their parts are loaded.

The Base never imports a feature: it reaches them only through this list, by name.
"""

from __future__ import annotations

import importlib

INSTALLED = (
    "notifications",
    "resources",
    "forecast",
    "rentals",
    "calendar",
    "voting",
    "badges",
)


def load_tables() -> None:
    """Register every feature's tables on the Base metadata (migrations need them all)."""
    for name in INSTALLED:
        importlib.import_module(f"app.{name}.models")
