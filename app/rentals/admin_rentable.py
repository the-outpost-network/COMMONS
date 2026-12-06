"""Admin page for rentable things: /admin/rentable*. Only for those who may manage rentable things.

Add, edit, archive/restore and delete (only without rentals). A thing has a
name, a type (space, vehicle, tool), where it is and a description; its id is
made from the name. The rules live in `app.rentals.rentables`. Every change is signed
into the decision log as `config.changed` (key `rentable.<id>`) in the
same transaction. Every POST needs the CSRF token and redirects afterwards, so
reloading never submits twice.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import ValidationError

from app.base import auth, config_log
from app.base.auth import DB, CurrentSession
from app.base.forms import spec_errors
from app.i18n import en
from app.rentals import rentables
from app.rentals.models import THING_TYPES, Rentable
from app.rentals.permissions import MANAGE_RENTABLES

MayManage = Annotated[CurrentSession, Depends(auth.require(MANAGE_RENTABLES))]
MayManageChecked = Annotated[CurrentSession, Depends(auth.require_with_csrf(MANAGE_RENTABLES))]

router = APIRouter(prefix="/admin/rentable")
FIELDS = ("name", "type", "location", "description")


def _render(request: Request, current: CurrentSession, template: str, status=200, **context):
    return request.app.state.templates.TemplateResponse(
        request,
        template,
        {"current": current, "nav": "settings", "section": "rentable", "types": THING_TYPES,
         **context},
        status_code=status,
    )  # fmt: skip


def _thing(db: DB, thing_id: int) -> Rentable:
    thing = rentables.get(db, thing_id)
    if thing is None:
        raise HTTPException(status_code=404)
    return thing


def _list(request, db, current, *, error=None, status=200, done=None) -> Response:
    return _render(
        request,
        current,
        "admin_rentable.html",
        status,
        title=en.RENTABLE_TITLE,
        things=rentables.list_all(db),
        done=en.RENTABLE_DONE.get(done or ""),
        error=error,
    )


def _form(request, current, form, errors, thing, status=200) -> Response:
    return _render(
        request,
        current,
        "admin_rentable_form.html",
        status,
        title=en.RENTABLE_EDIT_TITLE if thing else en.RENTABLE_NEW_TITLE,
        form=form,
        errors=errors,
        error=errors.get(""),
        thing=thing,
    )


def _form_values(thing: Rentable | None) -> dict[str, str]:
    if thing is None:
        return {"name": "", "type": "space", "location": "", "description": ""}
    return {
        "name": thing.name,
        "type": thing.type,
        "location": thing.location or "",
        "description": thing.description,
    }


async def _submitted(request: Request) -> dict[str, str]:
    raw = await request.form()
    out = {}
    for k in FIELDS:
        v = raw.get(k, "")
        out[k] = v[:600] if isinstance(v, str) else ""
    return out


def _spec(form: dict[str, str]):
    """The submitted form as a spec, or the errors per field."""
    data = {**form, "location": form["location"] or None}
    try:
        return rentables.ThingSpec.model_validate(data), {}
    except ValidationError as e:
        return None, spec_errors(e)


def _log(request: Request, db: DB, current: CurrentSession, slug: str, old, new) -> None:
    config_log.changed(
        db,
        request.app.state.log_signer,
        f"rentable.{slug}",
        old,
        new,
        actor=current.member.id,
        source="web",
    )


def _done(what: str) -> Response:
    return RedirectResponse(f"/admin/rentable?done={what}", status_code=303)


# --- routes ------------------------------------------------------------------


@router.get("")
def list_things(request: Request, db: DB, current: MayManage, done: str | None = None) -> Response:
    """Admin: list the rentable things, active first."""
    return _list(request, db, current, done=done)


@router.get("/new")
def new_thing(request: Request, current: MayManage) -> Response:
    """Admin: empty form for a new rentable thing."""
    return _form(request, current, _form_values(None), {}, None)


@router.post("")
async def create_thing(request: Request, db: DB, current: MayManageChecked) -> Response:
    """Admin: add a rentable thing; logged as config.changed."""
    form = await _submitted(request)
    spec, errors = _spec(form)
    if spec is None:
        return _form(request, current, form, errors, None, 400)
    try:
        thing = rentables.create(db, spec)
    except rentables.RentablesError as e:
        db.rollback()
        return _form(request, current, form, {e.field or "": str(e)}, None, 409)
    _log(request, db, current, thing.slug, None, rentables.values(thing))
    db.commit()
    return _done("created")


@router.get("/{thing_id}/edit")
def edit_thing(request: Request, db: DB, current: MayManage, thing_id: int) -> Response:
    """Admin: form to change a rentable thing."""
    thing = _thing(db, thing_id)
    return _form(request, current, _form_values(thing), {}, thing)


@router.post("/{thing_id}")
async def update_thing(
    request: Request, db: DB, current: MayManageChecked, thing_id: int
) -> Response:
    """Admin: save changes to a rentable thing (its id stays); logged as config.changed."""
    thing = _thing(db, thing_id)
    form = await _submitted(request)
    spec, errors = _spec(form)
    if spec is None:
        return _form(request, current, form, errors, thing, 400)
    before = rentables.values(thing)
    try:
        rentables.update(db, thing, spec)
    except rentables.RentablesError as e:
        db.rollback()
        return _form(request, current, form, {e.field or "": str(e)}, thing, 409)
    _log(request, db, current, thing.slug, before, rentables.values(thing))
    db.commit()
    return _done("updated")


@router.post("/{thing_id}/archive")
def archive_thing(request: Request, db: DB, current: MayManageChecked, thing_id: int):
    """Admin: stop a thing being rented; its rentals stay. Logged."""
    thing = _thing(db, thing_id)
    before = rentables.values(thing)
    rentables.archive(db, thing)
    _log(request, db, current, thing.slug, before, rentables.values(thing))
    db.commit()
    return _done("archived")


@router.post("/{thing_id}/restore")
def restore_thing(request: Request, db: DB, current: MayManageChecked, thing_id: int):
    """Admin: bring an archived thing back. Logged."""
    thing = _thing(db, thing_id)
    before = rentables.values(thing)
    try:
        rentables.restore(db, thing)
    except rentables.RentablesError as e:
        db.rollback()
        return _list(request, db, current, error=str(e), status=409)
    _log(request, db, current, thing.slug, before, rentables.values(thing))
    db.commit()
    return _done("restored")


@router.get("/{thing_id}/delete")
def delete_confirm(request: Request, db: DB, current: MayManage, thing_id: int) -> Response:
    """Admin: ask before deleting a thing for good."""
    return _render(
        request, current, "admin_rentable_delete.html", title=en.RENTABLE_DELETE_TITLE,
        thing=_thing(db, thing_id),
    )  # fmt: skip


@router.post("/{thing_id}/delete")
def delete_thing(request: Request, db: DB, current: MayManageChecked, thing_id: int):
    """Admin: delete a thing nobody has rented (otherwise archive it). Logged."""
    thing = _thing(db, thing_id)
    slug, before = thing.slug, rentables.values(thing)
    try:
        rentables.delete(db, thing)
    except rentables.HasHistory as e:
        db.rollback()
        return _list(request, db, current, error=str(e), status=409)
    _log(request, db, current, slug, before, None)
    db.commit()
    return _done("deleted")


# Pages had these addresses before rentals had their name; saved links still work.
old_addresses = APIRouter()


@old_addresses.get("/admin/bookable{rest:path}")
def moved(request: Request, rest: str) -> Response:
    """Public: an old address, sent on to the page it moved to."""
    query = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(f"/admin/rentable{rest}{query}", status_code=301)
