"""The `rentable:` and `rentals:` sections of community.yaml.

Members rent vehicles and tools. A space is not rented: an entry of type "space",
or an old `spaces:` list, becomes a space on the property (for places to sleep and,
later, events), so a file written when spaces were rented still works. The names
the sections had before rentals had their name (`bookable:`, `bookings:`) are
still read, so no admin has to edit their file. These sections came after the
first boxes were seeded, so a box seeded before them reads the file once more for
them alone (`SEEDED_KEY`).
"""

from __future__ import annotations

from typing import Annotated, Any, ClassVar

from pydantic import AfterValidator, AliasChoices, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.base import community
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
from app.base.models import Space as SpaceRow
from app.rentals import rentables
from app.rentals.models import THING_TYPES
from app.rentals.rentables import RentalSettings, ThingSpec

SEEDED_KEY = "community_yaml.rentals_seeded_at"
SPACE = "space"


class Space(Strict):
    slug: Slug
    name: Name
    description: Description = ""


class FileThing(ThingSpec):
    """A `rentable:` entry; type "space" is read too, as a space on the property."""

    types: ClassVar[tuple[str, ...]] = (*THING_TYPES, SPACE)


def things(config: Any) -> list[ThingSpec]:
    """The vehicles and tools to rent."""
    return [
        ThingSpec.model_validate(t.model_dump(exclude_none=True))
        for t in config.rentable
        if t.type != SPACE
    ]


def spaces(config: Any) -> list[dict[str, Any]]:
    """`rentable:` entries of type "space", then an old `spaces:` list."""
    listed = [t for t in config.rentable if t.type == SPACE] + list(config.spaces)
    return [{"slug": s.slug, "name": s.name, "description": s.description} for s in listed]


def _check(config: Any) -> None:
    seen: set[str] = set()
    for name in [t.name for t in config.rentable] + [s.name for s in config.spaces]:
        if name.casefold() in seen:
            raise ValueError(f"the name {name!r} is used twice")
        seen.add(name.casefold())


def _add_space(db: Session, space: dict[str, Any]) -> None:
    slug = space["slug"] or rentables.slug_for(db, space["name"])
    if db.scalar(select(SpaceRow.id).where(SpaceRow.slug == slug)) is not None:
        raise CommunityConfigError(f"community.yaml: {slug!r} already exists")
    position = (db.scalar(select(func.max(SpaceRow.position))) or 0) + 1
    db.add(
        SpaceRow(
            slug=slug,
            name=space["name"],
            description=space["description"],
            property_id=community.main_property(db).id,
            rentable=True,
            position=position,
        )
    )
    db.flush()


def _seed(db: Session, config: Any) -> dict[str, Any]:
    try:
        for spec in things(config):
            rentables.create(db, spec)
    except rentables.RentablesError as e:
        raise CommunityConfigError(f"community.yaml: {e}") from None
    for space in spaces(config):
        _add_space(db, space)
    settings = config.rentals.model_dump(mode="json")
    db.add(ConfigKV(key=rentables.SETTINGS_KEY, value_json=settings))
    rented = [rentables.values(t) for t in rentables.list_all(db)]
    return {"rentable": rented, rentables.SETTINGS_KEY: settings}


SECTION = FileSection(
    fields={
        "rentable": (
            list[FileThing],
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
