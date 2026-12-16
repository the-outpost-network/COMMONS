"""Settings page for the checklists for arriving and leaving: /admin/checklists*. For
those who may change the settings.

Add, change, move and delete points; the rules live in `app.bookings.checklists`.
Every change is signed into the decision log as `config.changed` (key
`checklist.<number>`) in the same transaction. Every POST needs the CSRF token and
redirects afterwards, so reloading never submits twice.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import ValidationError

from app.base import auth, config_log
from app.base.auth import DB, CurrentSession
from app.base.forms import spec_errors
from app.base.permissions import MANAGE_SETTINGS
from app.bookings import checklists, places
from app.bookings.models import CHECKLISTS, PLACE_KINDS, ChecklistPoint
from app.i18n import en

MayManage = Annotated[CurrentSession, Depends(auth.require(MANAGE_SETTINGS))]
MayManageChecked = Annotated[CurrentSession, Depends(auth.require_with_csrf(MANAGE_SETTINGS))]

router = APIRouter(prefix="/admin/checklists")
HOME = "/admin/checklists"
FIELDS = ("checklist", "text", "only")


def _render(request: Request, current: CurrentSession, template: str, status=200, **context):
    return request.app.state.templates.TemplateResponse(
        request,
        template,
        {"current": current, "nav": "settings", "section": "checklists", **context},
        status_code=status,
    )


def _key(point: ChecklistPoint) -> str:
    return f"checklist.{point.id}"


def _log(request: Request, db: DB, current: CurrentSession, key: str, old, new) -> None:
    config_log.changed(
        db, request.app.state.log_signer, key, old, new, actor=current.member.id, source="web"
    )


def _done(what: str) -> Response:
    return RedirectResponse(f"{HOME}?done={what}", status_code=303)


def _found(db: DB, point_id: int) -> ChecklistPoint:
    point = checklists.get(db, point_id)
    if point is None:
        raise HTTPException(status_code=404)
    return point


def _for_whom(db: DB) -> list[tuple[str, str]]:
    """The choices of whom a point is for: everyone, a kind of place, a space, the last."""
    choices = [("", en.CHECKLIST_ONLY_EVERYONE)]
    choices += [(f"{checklists.KIND_PREFIX}{k}", en.CHECKLIST_ONLY_KIND[k]) for k in PLACE_KINDS]
    choices += [
        (f"{checklists.SPACE_PREFIX}{s.id}", en.CHECKLIST_ONLY_SPACE.format(space=s.name))
        for s in places.spaces(db)
        if s.archived_at is None
    ]
    choices.append((checklists.LAST, en.CHECKLIST_ONLY_LAST))
    return choices


def _form(request, db, current, *, title, action, form, errors, point=None, status=200) -> Response:
    return _render(
        request,
        current,
        "admin_checklist_form.html",
        status,
        title=title,
        action=action,
        form=form,
        errors=errors,
        error=errors.get(""),
        for_whom=_for_whom(db),
        point=point,
    )


async def _submitted(request: Request) -> dict[str, str]:
    raw = await request.form()
    return {k: v[:600] if isinstance(v := raw.get(k, ""), str) else "" for k in FIELDS}


def _spec(form: dict[str, str]) -> tuple[checklists.PointSpec | None, dict[str, str]]:
    try:
        return checklists.PointSpec.model_validate(form), {}
    except ValidationError as e:
        return None, spec_errors(e)


@router.get("")
def list_points(request: Request, db: DB, current: MayManage, done: str | None = None):
    """Admin: both checklists with their points in order."""
    found = checklists.points(db)
    return _render(
        request,
        current,
        "admin_checklists.html",
        title=en.CHECKLISTS_TITLE,
        lists=[(c, [p for p in found if p.checklist == c]) for c in CHECKLISTS],
        only_text=checklists.only_text,
        done=en.CHECKLIST_DONE.get(done or ""),
    )


@router.get("/new")
def new_point(request: Request, db: DB, current: MayManage, checklist: str = "arriving"):
    """Admin: empty form for a new point."""
    if checklist not in CHECKLISTS:
        raise HTTPException(status_code=404)
    return _form(
        request, db, current, title=en.CHECKLIST_NEW_TITLE, action=HOME,
        form={"checklist": checklist, "text": "", "only": ""}, errors={},
    )  # fmt: skip


@router.post("")
async def create_point(request: Request, db: DB, current: MayManageChecked) -> Response:
    """Admin: add a point at the end of its checklist; logged as config.changed."""
    form = await _submitted(request)
    spec, errors = _spec(form)
    if spec is not None:
        try:
            point = checklists.create(db, spec)
        except checklists.ChecklistError as e:
            db.rollback()
            errors = {e.field or "": str(e)}
        else:
            _log(request, db, current, _key(point), None, checklists.values(point))
            db.commit()
            return _done("added")
    return _form(
        request, db, current, title=en.CHECKLIST_NEW_TITLE, action=HOME, form=form,
        errors=errors, status=422,
    )  # fmt: skip


def _point_form(point: ChecklistPoint) -> dict[str, Any]:
    return {"checklist": point.checklist, "text": point.text, "only": checklists.only_of(point)}


@router.get("/{point_id}/edit")
def edit_point(request: Request, db: DB, current: MayManage, point_id: int) -> Response:
    """Admin: change a point's words or for whom it is."""
    point = _found(db, point_id)
    return _form(
        request, db, current, title=en.CHECKLIST_EDIT_TITLE, action=f"{HOME}/{point.id}/edit",
        form=_point_form(point), errors={}, point=point,
    )  # fmt: skip


@router.post("/{point_id}/edit")
async def save_point(request: Request, db: DB, current: MayManageChecked, point_id: int):
    """Admin: save a point; it stays in its checklist and place. Logged."""
    point = _found(db, point_id)
    form = await _submitted(request) | {"checklist": point.checklist}
    spec, errors = _spec(form)
    if spec is not None:
        before = checklists.values(point)
        try:
            checklists.update(db, point, spec)
        except checklists.ChecklistError as e:
            db.rollback()
            errors = {e.field or "": str(e)}
        else:
            _log(request, db, current, _key(point), before, checklists.values(point))
            db.commit()
            return _done("changed")
    return _form(
        request, db, current, title=en.CHECKLIST_EDIT_TITLE, action=f"{HOME}/{point.id}/edit",
        form=form, errors=errors, point=point, status=422,
    )  # fmt: skip


def _move(request: Request, db: DB, current: CurrentSession, point_id: int, up: bool):
    point = _found(db, point_id)
    before = checklists.values(point)
    if checklists.move(db, point, up):
        _log(request, db, current, _key(point), before, checklists.values(point))
        db.commit()
    return _done("moved")


@router.post("/{point_id}/up")
def move_up(request: Request, db: DB, current: MayManageChecked, point_id: int) -> Response:
    """Admin: show a point one earlier. Logged."""
    return _move(request, db, current, point_id, up=True)


@router.post("/{point_id}/down")
def move_down(request: Request, db: DB, current: MayManageChecked, point_id: int) -> Response:
    """Admin: show a point one later. Logged."""
    return _move(request, db, current, point_id, up=False)


@router.get("/{point_id}/delete")
def delete_confirm(request: Request, db: DB, current: MayManage, point_id: int) -> Response:
    """Admin: ask before deleting a point."""
    point = _found(db, point_id)
    return _render(
        request, current, "admin_checklist_delete.html", title=en.CHECKLIST_EDIT_TITLE,
        point=point,
    )  # fmt: skip


@router.post("/{point_id}/delete")
def delete_point(request: Request, db: DB, current: MayManageChecked, point_id: int):
    """Admin: delete a point and what members ticked of it. Logged."""
    point = _found(db, point_id)
    before = checklists.values(point)
    key = _key(point)
    checklists.delete(db, point)
    _log(request, db, current, key, before, None)
    db.commit()
    return _done("deleted")
