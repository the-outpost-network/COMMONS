"""The community's settings for events (config key `events`)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.base.models import ConfigKV

SETTINGS_KEY = "events"


class EventSettings(BaseModel):
    """How long events take a space, and how COMMONS reminds people of them."""

    model_config = ConfigDict(extra="forbid")

    # An event without an end takes its space for this many hours.
    open_event_hours: int = Field(default=2, ge=1, le=24)
    # Who hasn't answered is asked once more this many days before the start.
    asks_again_days: int = Field(default=2, ge=1, le=14)
    # Who said yes or maybe is reminded this many hours before the start.
    reminds_before_hours: int = Field(default=3, ge=1, le=48)


def settings(db: Session) -> EventSettings:
    row = db.get(ConfigKV, SETTINGS_KEY)
    return EventSettings() if row is None else EventSettings.model_validate(row.value_json)
