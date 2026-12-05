"""The `bookable:` and `bookings:` sections of community.yaml.

An old `spaces:` list still works and means things of type "space". These
sections came after the first boxes were seeded, so a box seeded before them
reads the file once more for them alone (`SEEDED_KEY`).
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import AfterValidator, Field
from sqlalchemy.orm import Session

from app.base.community import (
    CommunityConfigError,
    Description,
    FileSection,
    Name,
    Slug,
    Strict,
    unique_slugs,
)
from app.base.models import ConfigKV
from app.rentals import bookables
from app.rentals.bookables import BookingSettings, ThingSpec

SEEDED_KEY = "community_yaml.bookings_seeded_at"


class Space(Strict):
    slug: Slug
    name: Name
    description: Description = ""


def all_things(config: Any) -> list[ThingSpec]:
    """`bookable`, then each entry of an old `spaces:` list as type "space"."""
    legacy = [
        ThingSpec(slug=s.slug, name=s.name, type="space", description=s.description)
        for s in config.spaces
    ]
    return [*config.bookable, *legacy]


def _check(config: Any) -> None:
    seen: set[str] = set()
    for thing in all_things(config):
        if thing.name.casefold() in seen:
            raise ValueError(f"the name {thing.name!r} is used for two bookable things")
        seen.add(thing.name.casefold())


def _seed(db: Session, config: Any) -> dict[str, Any]:
    try:
        for spec in all_things(config):
            bookables.create(db, spec)
    except bookables.BookablesError as e:
        raise CommunityConfigError(f"community.yaml: {e}") from None
    settings = config.bookings.model_dump(mode="json")
    db.add(ConfigKV(key=bookables.SETTINGS_KEY, value_json=settings))
    things = [bookables.values(t) for t in bookables.list_all(db)]
    return {"bookable": things, bookables.SETTINGS_KEY: settings}


SECTION = FileSection(
    fields={
        "bookable": (list[ThingSpec], Field(default_factory=list)),
        "spaces": (
            Annotated[list[Space], AfterValidator(unique_slugs)],
            Field(default_factory=list),
        ),
        "bookings": (BookingSettings, Field(default_factory=BookingSettings)),
    },
    seed=_seed,
    check=_check,
    seeded_key=SEEDED_KEY,
)
