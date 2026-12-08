"""Rentable (theatre, car, saw) and the community's rental settings.

A rentable thing has a name, a type (space, vehicle or tool), where it is, and a
description. The type decides what a rental of it asks for: a vehicle rental
can say where the member is going. The id (slug) is made from the name when the
thing is created and never changes, so the decision log can refer to it.
Active names are unique (any case), so chat can name a thing without
ambiguity. A thing with rentals is archived, never deleted: `delete` only
works while nothing refers to it, and the database enforces that.

The rental settings (`RentalSettings`, config key `rentals`) are community
settings, not constants: how long a rental without an end blocks the thing,
and when COMMONS reminds people.

The community.yaml seed and the admin page (app/rentals/admin_rentable.py) go through
`ThingSpec` and the functions here. Callers check permissions, log
`config.changed` (`values()` is what gets logged) and commit.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import delete as sql_delete
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.base import community
from app.base.models import ConfigKV, Space, utcnow
from app.rentals.models import THING_TYPES, Rentable

SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{1,31}$")
SETTINGS_KEY = "rentals"
OLD_REMINDER_SETTINGS = ("reminder_every_hours", "reminders_stop_after_hours")
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class RentablesError(ValueError):
    """A rule was broken; the message can be shown to an admin.

    ``field`` names the form field it belongs to, if any.
    """

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


class HasHistory(RentablesError):
    pass


def _one_line(v: str) -> str:
    v = " ".join(v.split())
    if any(ord(ch) < 32 for ch in v):
        raise ValueError("must be one line of text")
    return v


class ThingSpec(BaseModel):
    """One rentable thing as written in community.yaml or sent by the admin form."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=60)
    type: str
    location: str | None = Field(default=None, max_length=100)
    description: str = Field(default="", max_length=500)
    # Only for things carried over from an older community.yaml (`spaces:`).
    slug: str | None = Field(default=None, max_length=32)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _one_line(v)

    @field_validator("type")
    @classmethod
    def _type(cls, v: str) -> str:
        if v not in THING_TYPES:
            raise ValueError(f"must be {', '.join(THING_TYPES)}")
        return v

    @field_validator("location")
    @classmethod
    def _location(cls, v: str | None) -> str | None:
        return (_one_line(v) or None) if v is not None else None

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str | None) -> str | None:
        if v is not None and not SLUG_RE.match(v):
            raise ValueError(
                "use 2 to 32 lower-case letters, digits or '-', starting with a letter"
            )
        return v


class RentalSettings(BaseModel):
    """How rentals behave; community settings (config key `rentals`)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # A rental without an end lasts this long from its start.
    open_rental_hours: int = Field(
        default=2,
        ge=1,
        le=24,
        # Files written before rentals had their name say open_booking_hours.
        validation_alias=AliasChoices("open_rental_hours", "open_booking_hours"),
    )
    # No messages from COMMONS between these times (community time zone).
    quiet_hours_start: str = "22:00"
    quiet_hours_end: str = "08:00"

    @model_validator(mode="before")
    @classmethod
    def _without_reminder_settings(cls, v: Any) -> Any:
        """Files and stored settings from before rentals ended at their end time
        still have the reminder to give a thing back; it is gone, so its settings are."""
        if isinstance(v, dict):
            return {k: x for k, x in v.items() if k not in OLD_REMINDER_SETTINGS}
        return v

    @field_validator("quiet_hours_start", "quiet_hours_end", mode="before")
    @classmethod
    def _hhmm(cls, v: Any) -> Any:
        if not isinstance(v, str) or not HHMM_RE.match(v.strip()):
            raise ValueError('use a time like "22:00", in quotes')
        return v


def settings(db: Session) -> RentalSettings:
    """The community's rental settings (the defaults until someone sets them)."""
    row = db.get(ConfigKV, SETTINGS_KEY)
    return RentalSettings() if row is None else RentalSettings.model_validate(row.value_json)


# --- writing -------------------------------------------------------------------


def slug_for(db: Session, name: str) -> str:
    """A fixed id made from the name: "Big saw" -> "big-saw", unique ("saw-2")."""
    ascii_ = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-")[:28].strip("-")
    if not base or not base[0].isalpha():
        base = f"thing-{base}".strip("-")[:28]
    # A space added under Places to sleep has an id too; a rented space shares its thing's.
    taken = set(db.scalars(select(Rentable.slug))) | set(db.scalars(select(Space.slug)))
    slug, n = base, 2
    while slug in taken or not SLUG_RE.match(slug):
        slug, n = f"{base}-{n}", n + 1
    return slug


def _name_taken(db: Session, name: str, exclude_id: int | None) -> None:
    for other in db.scalars(select(Rentable).where(Rentable.archived_at.is_(None))):
        if other.id != exclude_id and other.name.casefold() == name.casefold():
            raise RentablesError(f"another thing is already called {other.name!r}", "name")


def _apply(thing: Rentable, spec: ThingSpec) -> None:
    thing.name = spec.name
    thing.type = spec.type
    thing.location = spec.location
    thing.description = spec.description


def _mirror_space(db: Session, thing: Rentable) -> None:
    """Keep the Base's `space` row of a rentable space in step with it.

    Spaces are in the Base (Rentals and Events use them too); rentals still point at
    `rentable` until Rentals moves onto `space`. A thing that stops being a space
    has its space archived.
    """
    space = db.scalar(select(Space).where(Space.slug == thing.slug))
    if thing.type != "space":
        if space is not None and space.archived_at is None:
            space.archived_at = utcnow()
            db.flush()
        return
    if space is None:
        space = Space(slug=thing.slug, property_id=community.main_property(db).id, rentable=True)
        db.add(space)
    space.name = thing.name
    space.description = thing.description
    space.position = thing.position
    space.archived_at = thing.archived_at
    db.flush()


def create(db: Session, spec: ThingSpec) -> Rentable:
    _name_taken(db, spec.name, None)
    if spec.slug is not None and db.scalar(select(Rentable.id).where(Rentable.slug == spec.slug)):
        raise RentablesError(f"{spec.slug!r} already exists", "slug")
    position = (db.scalar(select(func.max(Rentable.position))) or 0) + 1
    thing = Rentable(slug=spec.slug or slug_for(db, spec.name), position=position)
    _apply(thing, spec)
    db.add(thing)
    db.flush()
    _mirror_space(db, thing)
    return thing


def update(db: Session, thing: Rentable, spec: ThingSpec) -> None:
    """Change everything except the id, which stays what it was."""
    _name_taken(db, spec.name, thing.id)
    _apply(thing, spec)
    db.flush()
    _mirror_space(db, thing)


def archive(db: Session, thing: Rentable) -> None:
    """Stop it being rented; its rentals stay."""
    if thing.archived_at is None:
        thing.archived_at = utcnow()
        db.flush()
        _mirror_space(db, thing)


def restore(db: Session, thing: Rentable) -> None:
    if thing.archived_at is None:
        return
    # Its name may have been taken in the meantime.
    for other in db.scalars(select(Rentable).where(Rentable.archived_at.is_(None))):
        if other.name.casefold() == thing.name.casefold():
            raise RentablesError(f"another thing is already called {other.name!r}")
    thing.archived_at = None
    db.flush()
    _mirror_space(db, thing)


def delete(db: Session, thing: Rentable) -> None:
    """Remove it for good, only while nobody has rented it."""
    try:
        with db.begin_nested():
            db.execute(sql_delete(Space).where(Space.slug == thing.slug))
            db.delete(thing)
            db.flush()
    except IntegrityError as e:
        raise HasHistory(f"{thing.name} has rentals; archive it instead") from e


def values(thing: Rentable) -> dict[str, Any]:
    """What the decision log records about a thing (`config.changed` old and new)."""
    return {
        "slug": thing.slug,
        "name": thing.name,
        "type": thing.type,
        "location": thing.location,
        "description": thing.description,
        "archived": thing.archived_at is not None,
    }


# --- reading -------------------------------------------------------------------


def get(db: Session, thing_id: int) -> Rentable | None:
    return db.get(Rentable, thing_id)


def by_slug(db: Session, slug: str) -> Rentable | None:
    return db.scalar(select(Rentable).where(Rentable.slug == slug))


def list_all(db: Session) -> list[Rentable]:
    """Every thing, active first, each group in display order."""
    return list(
        db.scalars(
            select(Rentable).order_by(
                Rentable.archived_at.is_not(None), Rentable.position, Rentable.id
            )
        )
    )


def list_active(db: Session) -> list[Rentable]:
    """Things members can rent now, in display order."""
    return [t for t in list_all(db) if t.is_active]


def names(db: Session, slugs: set[str]) -> dict[str, str]:
    """Today's names of the things with these slugs, for old records that name them."""
    return {t.slug: t.name for t in db.scalars(select(Rentable).where(Rentable.slug.in_(slugs)))}
