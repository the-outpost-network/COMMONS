"""The `rentable:` and `rentals:` sections of community.yaml.

An old `spaces:` list still works and means things of type "space", and the
names the sections had before rentals had their name (`bookable:`, `bookings:`)
are still read, so no admin has to edit their file. These
sections came after the first boxes were seeded, so a box seeded before them
reads the file once more for them alone (`SEEDED_KEY`).
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import AfterValidator, AliasChoices, Field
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
from app.rentals import rentables
from app.rentals.rentables import RentalSettings, ThingSpec

SEEDED_KEY = "community_yaml.rentals_seeded_at"


class Space(Strict):
    slug: Slug
    name: Name
    description: Description = ""


def all_things(config: Any) -> list[ThingSpec]:
    """`rentable`, then each entry of an old `spaces:` list as type "space"."""
    legacy = [
        ThingSpec(slug=s.slug, name=s.name, type="space", description=s.description)
        for s in config.spaces
    ]
    return [*config.rentable, *legacy]


def _check(config: Any) -> None:
    seen: set[str] = set()
    for thing in all_things(config):
        if thing.name.casefold() in seen:
            raise ValueError(f"the name {thing.name!r} is used for two things to rent")
        seen.add(thing.name.casefold())


def _seed(db: Session, config: Any) -> dict[str, Any]:
    try:
        for spec in all_things(config):
            rentables.create(db, spec)
    except rentables.RentablesError as e:
        raise CommunityConfigError(f"community.yaml: {e}") from None
    settings = config.rentals.model_dump(mode="json")
    db.add(ConfigKV(key=rentables.SETTINGS_KEY, value_json=settings))
    things = [rentables.values(t) for t in rentables.list_all(db)]
    return {"rentable": things, rentables.SETTINGS_KEY: settings}


SECTION = FileSection(
    fields={
        "rentable": (
            list[ThingSpec],
            Field(default_factory=list, validation_alias=AliasChoices("rentable", "bookable")),
        ),
        "spaces": (
            Annotated[list[Space], AfterValidator(unique_slugs)],
            Field(default_factory=list),
        ),
        "rentals": (
            RentalSettings,
            Field(
                default_factory=RentalSettings,
                validation_alias=AliasChoices("rentals", "bookings"),
            ),
        ),
    },
    seed=_seed,
    check=_check,
    seeded_key=SEEDED_KEY,
)
