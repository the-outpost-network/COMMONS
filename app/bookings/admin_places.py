"""Settings page for the places to sleep: /admin/places*. For those who may change the settings.

Spaces with their camping and parking spots, the beds in each space, and the
community's tents: add, edit, archive and restore; beds and tents can also be
deleted while nothing refers to them. Archiving one that bookings still use shows
those bookings first. Also how bookings work: whether they need a confirmation, and
how long names are kept. The rules live in `app.bookings.places` and
`app.bookings.bookings`. Every change is signed into the decision log as
`config.changed` (keys `space.<slug>`, `bed.<number>`, `tent.<number>`, `bookings`)
in the same transaction. Every POST needs the CSRF
token and redirects afterwards, so reloading never submits twice.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel, ValidationError

from app.base import auth, config_log, members
from app.base.auth import DB, CurrentSession
from app.base.forms import spec_errors
from app.base.models import ConfigKV, Space
from app.base.permissions import MANAGE_SETTINGS
from app.bookings import bookings, places
from app.bookings.models import Bed, Booking, Tent
from app.i18n import en

MayManage = Annotated[CurrentSession, Depends(auth.require(MANAGE_SETTINGS))]
MayManageChecked = Annotated[CurrentSession, Depends(auth.require_with_csrf(MANAGE_SETTINGS))]

router = APIRouter(prefix="/admin/places")
HOME = "/admin/places"

SPACE_FIELDS = ("name", "description", "camping_spots", "parking_spots")
BED_FIELDS = ("name", "capacity")
TENT_FIELDS = ("name", "capacity", "spots_needed")


def _render(request: Request, current: CurrentSession, template: str, status=200, **context):
    return request.app.state.templates.TemplateResponse(
        request,
        template,
        {"current": current, "nav": "settings", "section": "places", **context},
        status_code=status,
    )


def _list(
    request, db, current, *, error=None, status=200, done=None, settings_error=None,
    booking_settings=None,
) -> Response:  # fmt: skip
    return _render(
        request,
        current,
        "admin_places.html",
        status,
        title=en.PLACES_TITLE,
        spaces=places.spaces(db),
        beds=places.beds_by_space(db),
        tents=places.community_tents(db),
        done=en.PLACES_DONE.get(done or ""),
        error=error,
        booking_settings=booking_settings or bookings.settings(db),
        settings_error=settings_error,
    )


def _form(
    request, current, *, title, action, fields, form, errors, locked=(), manage=None, status=200
):
    return _render(
        request,
        current,
        "admin_place_form.html",
        status,
        title=title,
        action=action,
        fields=fields,
        locked=locked,
        manage=manage,
        form=form,
        errors=errors,
        error=errors.get(""),
    )


async def _submitted(request: Request, fields: tuple[str, ...]) -> dict[str, str]:
    raw = await request.form()
    out = {}
    for k in fields:
        v = raw.get(k, "")
        out[k] = v[:600] if isinstance(v, str) else ""
    return out


def _spec(spec_type: type[BaseModel], form: dict[str, str]):
    """The submitted form as a spec, or the errors per field."""
    try:
        return spec_type.model_validate(form), {}
    except ValidationError as e:
        return None, spec_errors(e)


def _log(request: Request, db: DB, current: CurrentSession, key: str, old, new) -> None:
    config_log.changed(
        db, request.app.state.log_signer, key, old, new, actor=current.member.id, source="web"
    )


def _done(what: str) -> Response:
    return RedirectResponse(f"{HOME}?done={what}", status_code=303)


def _found(row):
    if row is None:
        raise HTTPException(status_code=404)
    return row


def _space_key(space: Space) -> str:
    return f"space.{space.slug}"


def _bed_key(bed: Bed) -> str:
    return f"bed.{bed.id}"


def _tent_key(tent: Tent) -> str:
    return f"tent.{tent.id}"


def _space_form(space: Space | None) -> dict[str, Any]:
    if space is None:
        return {"name": "", "description": "", "camping_spots": "0", "parking_spots": "0"}
    return {
        "name": space.name,
        "description": space.description,
        "camping_spots": str(space.camping_spots),
        "parking_spots": str(space.parking_spots),
    }


def _bed_form(bed: Bed | None) -> dict[str, Any]:
    if bed is None:
        return {"name": "", "capacity": "1"}
    return {"name": bed.name, "capacity": str(bed.capacity)}


def _tent_form(tent: Tent | None) -> dict[str, Any]:
    if tent is None:
        return {"name": "", "capacity": "2", "spots_needed": "1"}
    return {
        "name": tent.name,
        "capacity": str(tent.capacity),
        "spots_needed": str(tent.spots_needed),
    }


def _space_locked(space: Space | None) -> tuple[str, ...]:
    # A rented space's name and description are kept in step with Things to rent.
    return ("name", "description") if space is not None and space.rentable else ()


def _change(
    request: Request,
    db: DB,
    current: CurrentSession,
    key: str,
    values: Callable[[], dict[str, Any]],
    act: Callable[[], None],
    done: str,
) -> Response:
    """Archive, restore or delete one place, and sign it; a refusal shows on the list."""
    before = values()
    try:
        act()
    except places.PlacesError as e:
        db.rollback()
        return _list(request, db, current, error=str(e), status=409)
    _log(request, db, current, key, before, None if done == "deleted" else values())
    db.commit()
    return _done(done)


def _booking_line(db: DB, booking: Booking) -> str:
    if booking.member is not None:
        who = members.member_name(booking.member)
    else:
        who = booking.external.name if booking.external else en.PLACES_ARCHIVE_NAMES_REMOVED
    return en.PLACES_ARCHIVE_BOOKING.format(
        who=who,
        first=f"{booking.arrives_on:%-d %B %Y}",
        leaving=f"{booking.leaves_on:%-d %B %Y}",
        people=booking.people,
    )


async def _archive(
    request: Request, db: DB, current: CurrentSession, *, name: str, action: str,
    upcoming: list[Booking], change: Callable[[], Response],
) -> Response:  # fmt: skip
    """Archive at once, or first show the bookings that still use the place."""
    if upcoming and (await request.form()).get("anyway") != "yes":
        return _render(
            request, current, "admin_place_archive.html",
            title=en.PLACES_ARCHIVE_TITLE.format(name=name), action=action,
            upcoming=[_booking_line(db, b) for b in upcoming],
        )  # fmt: skip
    return change()


# --- the list --------------------------------------------------------------------


@router.get("")
def list_places(request: Request, db: DB, current: MayManage, done: str | None = None) -> Response:
    """Admin: the spaces with their beds and spots, and the community's tents."""
    return _list(request, db, current, done=done)


@router.post("/bookings")
async def save_booking_settings(request: Request, db: DB, current: MayManageChecked) -> Response:
    """Admin: whether bookings need a confirmation and how long names are kept. Logged."""
    form = await _submitted(request, ("needs_confirmation", "names_kept_days"))
    submitted = {
        "needs_confirmation": form["needs_confirmation"] == "yes",
        "names_kept_days": form["names_kept_days"].strip(),
    }
    try:
        new = bookings.BookingSettings.model_validate(submitted)
    except ValidationError as e:
        shown = bookings.settings(db).model_copy(
            update={"needs_confirmation": submitted["needs_confirmation"]}
        )
        error = spec_errors(e).get("names_kept_days", en.PLACES_BOOKINGS_SETTINGS_BAD)
        return _list(request, db, current, settings_error=error, status=422, booking_settings=shown)
    before = bookings.settings(db).model_dump()
    row = db.get(ConfigKV, bookings.SETTINGS_KEY)
    if row is None:
        db.add(ConfigKV(key=bookings.SETTINGS_KEY, value_json=new.model_dump()))
    else:
        row.value_json = new.model_dump()
    _log(request, db, current, bookings.SETTINGS_KEY, before, new.model_dump())
    db.commit()
    return _done("bookings_saved")


# --- spaces ------------------------------------------------------------------------


@router.get("/spaces/new")
def new_space(request: Request, current: MayManage) -> Response:
    """Admin: empty form for a new space, such as a meadow for tents."""
    return _form(
        request, current, title=en.PLACES_NEW_SPACE, action=f"{HOME}/spaces",
        fields=SPACE_FIELDS, form=_space_form(None), errors={},
    )  # fmt: skip


@router.post("/spaces")
async def create_space(request: Request, db: DB, current: MayManageChecked) -> Response:
    """Admin: add a space; logged as config.changed."""
    form = await _submitted(request, SPACE_FIELDS)
    spec, errors = _spec(places.SpaceSpec, form)
    if spec is not None:
        try:
            space = places.create_space(db, spec)
        except places.PlacesError as e:
            db.rollback()
            errors = {e.field or "": str(e)}
    if errors:
        return _form(
            request, current, title=en.PLACES_NEW_SPACE, action=f"{HOME}/spaces",
            fields=SPACE_FIELDS, form=form, errors=errors, status=400,
        )  # fmt: skip
    _log(request, db, current, _space_key(space), None, places.space_values(space))
    db.commit()
    return _done("space_added")


@router.get("/spaces/{space_id}/edit")
def edit_space(request: Request, db: DB, current: MayManage, space_id: int) -> Response:
    """Admin: form to change a space and its spots."""
    space = _found(places.get_space(db, space_id))
    return _form(
        request, current, title=en.PLACES_EDIT_SPACE.format(name=space.name),
        action=f"{HOME}/spaces/{space.id}", fields=SPACE_FIELDS, form=_space_form(space),
        errors={}, locked=_space_locked(space),
    )  # fmt: skip


@router.post("/spaces/{space_id}")
async def update_space(request: Request, db: DB, current: MayManageChecked, space_id: int):
    """Admin: save a space's name, description and spots; logged as config.changed."""
    space = _found(places.get_space(db, space_id))
    form = await _submitted(request, SPACE_FIELDS)
    if space.rentable:
        form.update(name=space.name, description=space.description)
    spec, errors = _spec(places.SpaceSpec, form)
    before = places.space_values(space)
    if spec is not None:
        try:
            places.update_space(db, space, spec)
        except places.PlacesError as e:
            db.rollback()
            errors = {e.field or "": str(e)}
    if errors:
        return _form(
            request, current, title=en.PLACES_EDIT_SPACE.format(name=space.name),
            action=f"{HOME}/spaces/{space.id}", fields=SPACE_FIELDS, form=form, errors=errors,
            locked=_space_locked(space), status=400,
        )  # fmt: skip
    _log(request, db, current, _space_key(space), before, places.space_values(space))
    db.commit()
    return _done("space_changed")


@router.post("/spaces/{space_id}/archive")
async def archive_space(request: Request, db: DB, current: MayManageChecked, space_id: int):
    """Admin: archive a space nobody uses any more; its beds stay with it. Logged."""
    space = _found(places.get_space(db, space_id))
    return await _archive(
        request, db, current, name=space.name, action=f"{HOME}/spaces/{space.id}",
        upcoming=bookings.upcoming_in(db, space=space),
        change=lambda: _change(
            request, db, current, _space_key(space), lambda: places.space_values(space),
            lambda: places.archive_space(db, space), "archived",
        ),
    )  # fmt: skip


@router.post("/spaces/{space_id}/restore")
def restore_space(request: Request, db: DB, current: MayManageChecked, space_id: int):
    """Admin: bring an archived space back. Logged."""
    space = _found(places.get_space(db, space_id))
    return _change(
        request, db, current, _space_key(space), lambda: places.space_values(space),
        lambda: places.restore_space(db, space), "restored",
    )  # fmt: skip


# --- beds --------------------------------------------------------------------------


@router.get("/spaces/{space_id}/beds/new")
def new_bed(request: Request, db: DB, current: MayManage, space_id: int) -> Response:
    """Admin: empty form for a new bed in a space."""
    space = _found(places.get_space(db, space_id))
    return _form(
        request, current, title=en.PLACES_NEW_BED.format(space=space.name),
        action=f"{HOME}/spaces/{space.id}/beds", fields=BED_FIELDS, form=_bed_form(None),
        errors={},
    )  # fmt: skip


@router.post("/spaces/{space_id}/beds")
async def create_bed(request: Request, db: DB, current: MayManageChecked, space_id: int):
    """Admin: add a bed to a space; logged as config.changed."""
    space = _found(places.get_space(db, space_id))
    form = await _submitted(request, BED_FIELDS)
    spec, errors = _spec(places.BedSpec, form)
    if spec is not None:
        try:
            bed = places.create_bed(db, space, spec)
        except places.PlacesError as e:
            db.rollback()
            errors = {e.field or "": str(e)}
    if errors:
        return _form(
            request, current, title=en.PLACES_NEW_BED.format(space=space.name),
            action=f"{HOME}/spaces/{space.id}/beds", fields=BED_FIELDS, form=form,
            errors=errors, status=400,
        )  # fmt: skip
    _log(request, db, current, _bed_key(bed), None, places.bed_values(bed))
    db.commit()
    return _done("bed_added")


@router.get("/beds/{bed_id}/edit")
def edit_bed(request: Request, db: DB, current: MayManage, bed_id: int) -> Response:
    """Admin: form to change a bed."""
    bed = _found(places.get_bed(db, bed_id))
    return _form(
        request, current, title=en.PLACES_EDIT_BED.format(name=bed.name, space=bed.space.name),
        action=f"{HOME}/beds/{bed.id}", fields=BED_FIELDS, form=_bed_form(bed), errors={},
        manage={"base": f"{HOME}/beds/{bed.id}", "active": bed.is_active},
    )  # fmt: skip


@router.post("/beds/{bed_id}")
async def update_bed(request: Request, db: DB, current: MayManageChecked, bed_id: int):
    """Admin: save a bed's name and how many it sleeps; logged as config.changed."""
    bed = _found(places.get_bed(db, bed_id))
    form = await _submitted(request, BED_FIELDS)
    spec, errors = _spec(places.BedSpec, form)
    before = places.bed_values(bed)
    if spec is not None:
        try:
            places.update_bed(db, bed, spec)
        except places.PlacesError as e:
            db.rollback()
            errors = {e.field or "": str(e)}
    if errors:
        return _form(
            request, current, title=en.PLACES_EDIT_BED.format(name=bed.name, space=bed.space.name),
            action=f"{HOME}/beds/{bed.id}", fields=BED_FIELDS, form=form, errors=errors,
            status=400,
        )  # fmt: skip
    _log(request, db, current, _bed_key(bed), before, places.bed_values(bed))
    db.commit()
    return _done("bed_changed")


@router.post("/beds/{bed_id}/archive")
async def archive_bed(request: Request, db: DB, current: MayManageChecked, bed_id: int):
    """Admin: stop offering a bed. Logged."""
    bed = _found(places.get_bed(db, bed_id))
    return await _archive(
        request, db, current, name=bed.name, action=f"{HOME}/beds/{bed.id}",
        upcoming=bookings.upcoming_in(db, bed=bed),
        change=lambda: _change(
            request, db, current, _bed_key(bed), lambda: places.bed_values(bed),
            lambda: places.archive_bed(db, bed), "archived",
        ),
    )  # fmt: skip


@router.post("/beds/{bed_id}/restore")
def restore_bed(request: Request, db: DB, current: MayManageChecked, bed_id: int):
    """Admin: offer an archived bed again. Logged."""
    bed = _found(places.get_bed(db, bed_id))
    return _change(
        request, db, current, _bed_key(bed), lambda: places.bed_values(bed),
        lambda: places.restore_bed(db, bed), "restored",
    )  # fmt: skip


@router.get("/beds/{bed_id}/delete")
def delete_bed_confirm(request: Request, db: DB, current: MayManage, bed_id: int) -> Response:
    """Admin: ask before deleting a bed for good."""
    bed = _found(places.get_bed(db, bed_id))
    return _render(
        request, current, "admin_place_delete.html", title=en.PLACES_DELETE_TITLE,
        name=bed.name, action=f"{HOME}/beds/{bed.id}", is_active=bed.is_active,
    )  # fmt: skip


@router.post("/beds/{bed_id}/delete")
def delete_bed(request: Request, db: DB, current: MayManageChecked, bed_id: int):
    """Admin: delete a bed nothing refers to (otherwise archive it). Logged."""
    bed = _found(places.get_bed(db, bed_id))
    return _change(
        request, db, current, _bed_key(bed), lambda: places.bed_values(bed),
        lambda: places.delete_bed(db, bed), "deleted",
    )  # fmt: skip


# --- the community's tents ---------------------------------------------------------


@router.get("/tents/new")
def new_tent(request: Request, current: MayManage) -> Response:
    """Admin: empty form for a new tent of the community's."""
    return _form(
        request, current, title=en.PLACES_NEW_TENT, action=f"{HOME}/tents",
        fields=TENT_FIELDS, form=_tent_form(None), errors={},
    )  # fmt: skip


@router.post("/tents")
async def create_tent(request: Request, db: DB, current: MayManageChecked) -> Response:
    """Admin: add one of the community's tents; logged as config.changed."""
    form = await _submitted(request, TENT_FIELDS)
    spec, errors = _spec(places.TentSpec, form)
    if spec is not None:
        try:
            tent = places.create_community_tent(db, spec)
        except places.PlacesError as e:
            db.rollback()
            errors = {e.field or "": str(e)}
    if errors:
        return _form(
            request, current, title=en.PLACES_NEW_TENT, action=f"{HOME}/tents",
            fields=TENT_FIELDS, form=form, errors=errors, status=400,
        )  # fmt: skip
    _log(request, db, current, _tent_key(tent), None, places.tent_values(tent))
    db.commit()
    return _done("tent_added")


@router.get("/tents/{tent_id}/edit")
def edit_tent(request: Request, db: DB, current: MayManage, tent_id: int) -> Response:
    """Admin: form to change one of the community's tents."""
    tent = _found(places.get_community_tent(db, tent_id))
    return _form(
        request, current, title=en.PLACES_EDIT_TENT.format(name=tent.name),
        action=f"{HOME}/tents/{tent.id}", fields=TENT_FIELDS, form=_tent_form(tent), errors={},
    )  # fmt: skip


@router.post("/tents/{tent_id}")
async def update_tent(request: Request, db: DB, current: MayManageChecked, tent_id: int):
    """Admin: save a tent's name, how many it sleeps and the spots it takes; logged."""
    tent = _found(places.get_community_tent(db, tent_id))
    form = await _submitted(request, TENT_FIELDS)
    spec, errors = _spec(places.TentSpec, form)
    before = places.tent_values(tent)
    if spec is not None:
        try:
            places.update_tent(db, tent, spec)
        except places.PlacesError as e:
            db.rollback()
            errors = {e.field or "": str(e)}
    if errors:
        return _form(
            request, current, title=en.PLACES_EDIT_TENT.format(name=tent.name),
            action=f"{HOME}/tents/{tent.id}", fields=TENT_FIELDS, form=form, errors=errors,
            status=400,
        )  # fmt: skip
    _log(request, db, current, _tent_key(tent), before, places.tent_values(tent))
    db.commit()
    return _done("tent_changed")


@router.post("/tents/{tent_id}/archive")
async def archive_tent(request: Request, db: DB, current: MayManageChecked, tent_id: int):
    """Admin: stop offering a tent. Logged."""
    tent = _found(places.get_community_tent(db, tent_id))
    return await _archive(
        request, db, current, name=tent.name, action=f"{HOME}/tents/{tent.id}",
        upcoming=bookings.upcoming_in(db, tent=tent),
        change=lambda: _change(
            request, db, current, _tent_key(tent), lambda: places.tent_values(tent),
            lambda: places.archive_tent(db, tent), "archived",
        ),
    )  # fmt: skip


@router.post("/tents/{tent_id}/restore")
def restore_tent(request: Request, db: DB, current: MayManageChecked, tent_id: int):
    """Admin: offer an archived tent again. Logged."""
    tent = _found(places.get_community_tent(db, tent_id))
    return _change(
        request, db, current, _tent_key(tent), lambda: places.tent_values(tent),
        lambda: places.restore_tent(db, tent), "restored",
    )  # fmt: skip


@router.get("/tents/{tent_id}/delete")
def delete_tent_confirm(request: Request, db: DB, current: MayManage, tent_id: int) -> Response:
    """Admin: ask before deleting a tent for good."""
    tent = _found(places.get_community_tent(db, tent_id))
    return _render(
        request, current, "admin_place_delete.html", title=en.PLACES_DELETE_TITLE,
        name=tent.name, action=f"{HOME}/tents/{tent.id}", is_active=tent.is_active,
    )  # fmt: skip


@router.post("/tents/{tent_id}/delete")
def delete_tent(request: Request, db: DB, current: MayManageChecked, tent_id: int):
    """Admin: delete a tent nothing refers to (otherwise archive it). Logged."""
    tent = _found(places.get_community_tent(db, tent_id))
    return _change(
        request, db, current, _tent_key(tent), lambda: places.tent_values(tent),
        lambda: places.delete_tent(db, tent), "deleted",
    )  # fmt: skip
