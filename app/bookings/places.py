"""Places to sleep: spaces with their spots, the beds in them, the community's tents,
and the tents and vans members bring.

The one place their rules live; the settings page (app/bookings/admin_places.py) and
booking on the web and in chat go through here. Names are unique where people choose
between them: a space among the active spaces, a bed among the active beds of its
space, a tent among the community's active tents, a member's own tent or van among
theirs.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete as sql_delete
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.base import community
from app.base.models import Space, User, utcnow
from app.bookings.models import MOST_PEOPLE, MOST_SPOTS, Bed, Tent, Van
from app.bookings.permissions import BOOK
from app.i18n import en

SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
MOST_SPACE_SPOTS = 500

Name = Annotated[str, Field(min_length=1, max_length=60)]
People = Annotated[int, Field(ge=1, le=MOST_PEOPLE)]
SpaceSpots = Annotated[int, Field(ge=0, le=MOST_SPACE_SPOTS)]


class PlacesError(Exception):
    """A change the rules refuse; `field` names the form field it is about."""

    def __init__(self, message: str, field: str | None = None):
        super().__init__(message)
        self.field = field


class HasHistory(PlacesError):
    """Something refers to it, so it can only be archived."""


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SpaceSpec(Spec):
    name: Name
    description: Annotated[str, Field(max_length=500)] = ""
    camping_spots: SpaceSpots = 0
    parking_spots: SpaceSpots = 0


class BedSpec(Spec):
    name: Name
    capacity: People


class TentSpec(Spec):
    name: Name
    capacity: People
    spots_needed: Annotated[int, Field(ge=1, le=MOST_SPOTS)] = 1


class OwnSpec(Spec):
    """A member's own tent or van; a van takes one parking spot."""

    kind: Annotated[str, Field(pattern="^(tent|van)$")]
    name: Name
    capacity: People
    spots_needed: Annotated[int, Field(ge=1, le=MOST_SPOTS)] = 1


# --- reading -------------------------------------------------------------------


def spaces(db: Session) -> list[Space]:
    """Every space, active first, in the community's order."""
    return list(
        db.scalars(
            select(Space).order_by(Space.archived_at.is_not(None), Space.position, Space.name)
        )
    )


def beds_by_space(db: Session) -> dict[int, list[Bed]]:
    found: dict[int, list[Bed]] = {}
    for bed in db.scalars(select(Bed).order_by(Bed.archived_at.is_not(None), Bed.name)):
        found.setdefault(bed.space_id, []).append(bed)
    return found


def community_tents(db: Session) -> list[Tent]:
    return list(
        db.scalars(
            select(Tent)
            .where(Tent.owner_id.is_(None))
            .order_by(Tent.archived_at.is_not(None), Tent.name)
        )
    )


def own_tents(db: Session, member: User) -> list[Tent]:
    return list(
        db.scalars(
            select(Tent)
            .where(Tent.owner_id == member.id, Tent.archived_at.is_(None))
            .order_by(Tent.id)
        )
    )


def own_vans(db: Session, member: User) -> list[Van]:
    return list(
        db.scalars(
            select(Van).where(Van.owner_id == member.id, Van.archived_at.is_(None)).order_by(Van.id)
        )
    )


def camping_spaces(db: Session) -> list[Space]:
    """Active spaces with room for tents or vans."""
    return [
        s
        for s in spaces(db)
        if s.archived_at is None and (s.camping_spots > 0 or s.parking_spots > 0)
    ]


def get_space(db: Session, space_id: int) -> Space | None:
    return db.get(Space, space_id)


def get_bed(db: Session, bed_id: int) -> Bed | None:
    return db.get(Bed, bed_id)


def get_community_tent(db: Session, tent_id: int) -> Tent | None:
    tent = db.get(Tent, tent_id)
    return tent if tent is not None and tent.owner_id is None else None


# --- what the decision log records ---------------------------------------------------


def space_values(space: Space) -> dict[str, Any]:
    return {
        "name": space.name,
        "description": space.description,
        "camping_spots": space.camping_spots,
        "parking_spots": space.parking_spots,
        "archived": space.archived_at is not None,
    }


def bed_values(bed: Bed) -> dict[str, Any]:
    return {
        "name": bed.name,
        "space": bed.space.slug,
        "capacity": bed.capacity,
        "archived": bed.archived_at is not None,
    }


def tent_values(tent: Tent) -> dict[str, Any]:
    return {
        "name": tent.name,
        "capacity": tent.capacity,
        "spots_needed": tent.spots_needed,
        "archived": tent.archived_at is not None,
    }


# --- spaces --------------------------------------------------------------------


def _space_slug(db: Session, name: str) -> str:
    """A fixed id made from the name: "Lower meadow" -> "lower-meadow", unique."""
    ascii_ = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-")[:34].strip("-")
    if not base or not base[0].isalpha():
        base = f"space-{base}".strip("-")[:34]
    taken = set(db.scalars(select(Space.slug)))
    slug, n = base, 2
    while slug in taken or not SLUG_RE.match(slug):
        slug, n = f"{base}-{n}", n + 1
    return slug


def _space_name_taken(db: Session, name: str, exclude_id: int | None) -> None:
    for other in db.scalars(select(Space).where(Space.archived_at.is_(None))):
        if other.id != exclude_id and other.name.casefold() == name.casefold():
            raise PlacesError(en.PLACES_SPACE_NAME_TAKEN.format(name=other.name), "name")


def create_space(db: Session, spec: SpaceSpec) -> Space:
    _space_name_taken(db, spec.name, None)
    position = (db.scalar(select(func.max(Space.position))) or 0) + 1
    space = Space(
        slug=_space_slug(db, spec.name),
        property_id=community.main_property(db).id,
        name=spec.name,
        description=spec.description,
        camping_spots=spec.camping_spots,
        parking_spots=spec.parking_spots,
        position=position,
    )
    db.add(space)
    db.flush()
    return space


def update_space(db: Session, space: Space, spec: SpaceSpec) -> None:
    _space_name_taken(db, spec.name, space.id)
    space.name = spec.name
    space.description = spec.description
    space.camping_spots = spec.camping_spots
    space.parking_spots = spec.parking_spots
    db.flush()


def archive_space(db: Session, space: Space) -> None:
    if space.archived_at is None:
        space.archived_at = utcnow()
        db.flush()


def restore_space(db: Session, space: Space) -> None:
    if space.archived_at is None:
        return
    _space_name_taken(db, space.name, space.id)
    space.archived_at = None
    db.flush()


# --- beds ----------------------------------------------------------------------


def _bed_name_taken(db: Session, space: Space, name: str, exclude_id: int | None) -> None:
    others = db.scalars(select(Bed).where(Bed.space_id == space.id, Bed.archived_at.is_(None)))
    for other in others:
        if other.id != exclude_id and other.name.casefold() == name.casefold():
            raise PlacesError(
                en.PLACES_BED_NAME_TAKEN.format(name=other.name, space=space.name), "name"
            )


def create_bed(db: Session, space: Space, spec: BedSpec) -> Bed:
    if space.archived_at is not None:
        raise PlacesError(en.PLACES_SPACE_ARCHIVED.format(name=space.name))
    _bed_name_taken(db, space, spec.name, None)
    bed = Bed(space=space, name=spec.name, capacity=spec.capacity)
    db.add(bed)
    db.flush()
    return bed


def update_bed(db: Session, bed: Bed, spec: BedSpec) -> None:
    _bed_name_taken(db, bed.space, spec.name, bed.id)
    bed.name = spec.name
    bed.capacity = spec.capacity
    db.flush()


def archive_bed(db: Session, bed: Bed) -> None:
    if bed.archived_at is None:
        bed.archived_at = utcnow()
        db.flush()


def restore_bed(db: Session, bed: Bed) -> None:
    if bed.archived_at is None:
        return
    _bed_name_taken(db, bed.space, bed.name, bed.id)
    bed.archived_at = None
    db.flush()


def delete_bed(db: Session, bed: Bed) -> None:
    """Remove it for good, only while nothing refers to it."""
    _delete(db, Bed, bed.id, bed.name)


# --- the community's tents -------------------------------------------------------


def _tent_name_taken(db: Session, property_id: int, name: str, exclude_id: int | None) -> None:
    others = db.scalars(
        select(Tent).where(
            Tent.property_id == property_id, Tent.owner_id.is_(None), Tent.archived_at.is_(None)
        )
    )
    for other in others:
        if other.id != exclude_id and other.name.casefold() == name.casefold():
            raise PlacesError(en.PLACES_TENT_NAME_TAKEN.format(name=other.name), "name")


def create_community_tent(db: Session, spec: TentSpec) -> Tent:
    property_id = community.main_property(db).id
    _tent_name_taken(db, property_id, spec.name, None)
    tent = Tent(
        property_id=property_id,
        name=spec.name,
        capacity=spec.capacity,
        spots_needed=spec.spots_needed,
    )
    db.add(tent)
    db.flush()
    return tent


def update_tent(db: Session, tent: Tent, spec: TentSpec) -> None:
    _tent_name_taken(db, tent.property_id, spec.name, tent.id)
    tent.name = spec.name
    tent.capacity = spec.capacity
    tent.spots_needed = spec.spots_needed
    db.flush()


def archive_tent(db: Session, tent: Tent) -> None:
    if tent.archived_at is None:
        tent.archived_at = utcnow()
        db.flush()


def restore_tent(db: Session, tent: Tent) -> None:
    if tent.archived_at is None:
        return
    _tent_name_taken(db, tent.property_id, tent.name, tent.id)
    tent.archived_at = None
    db.flush()


def delete_tent(db: Session, tent: Tent) -> None:
    """Remove it for good, only while nothing refers to it."""
    _delete(db, Tent, tent.id, tent.name)


def _delete(db: Session, table: type[Bed] | type[Tent], row_id: int, name: str) -> None:
    try:
        with db.begin_nested():
            db.execute(sql_delete(table).where(table.id == row_id))
    except IntegrityError as e:
        raise HasHistory(en.PLACES_HAS_HISTORY.format(name=name)) from e
    db.expire_all()


# --- what members bring ---------------------------------------------------------------


def add_own(db: Session, member: User, spec: OwnSpec) -> Tent | Van:
    """A tent or van the member brings, to book now and again next time."""
    if not member.may(BOOK):
        raise PlacesError(en.BOOKING_NOT_ALLOWED)
    mine = own_tents(db, member) if spec.kind == "tent" else own_vans(db, member)
    if any(o.name.casefold() == spec.name.casefold() for o in mine):
        raise PlacesError(en.BOOKING_OWN_NAME_TAKEN.format(name=spec.name), "name")
    if spec.kind == "tent":
        brought: Tent | Van = Tent(
            property_id=community.main_property(db).id,
            owner_id=member.id,
            name=spec.name,
            capacity=spec.capacity,
            spots_needed=spec.spots_needed,
        )
    else:
        brought = Van(owner_id=member.id, name=spec.name, capacity=spec.capacity)
    db.add(brought)
    db.flush()
    return brought
