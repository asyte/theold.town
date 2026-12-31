"""Compare, review, remove and order a photograph's additional images."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from starlette.exceptions import HTTPException

from app.activity import record_activity, snapshot
from app.admin.photo_publication import LockedPhoto
from app.admin.photos import Database, Editor, Original, version_for_photo
from app.admin.shell import confirmation_page, flash
from app.admin.version_form import INCOMPATIBLE_LICENSE, KINDS, NO_ALTERATIONS
from app.db import utc_now
from app.hosts import SiteKind, site_route
from app.i18n import gettext
from app.images.removals import remove_retired, retire
from app.models.activity import ActivityAction
from app.models.municipality import Municipality
from app.models.photo import (
    ALTERED,
    ImageAsset,
    ImageKind,
    Photograph,
    PhotoMove,
    derivatives_allowed,
)
from app.rights import CreativeCommons, project_licenses
from app.storage import PRIVATE_DEFAULT, StorageDep
from app.templating import templates

router = APIRouter(
    prefix="/photos/{photo_id}/versions/{asset_id}", route_class=site_route(SiteKind.ADMIN)
)


async def _version(db: Database, photo: Photograph, asset_id: uuid.UUID) -> ImageAsset:
    asset = await version_for_photo(db, photo, asset_id)
    if asset.kind == ImageKind.ORIGINAL:
        raise HTTPException(404)
    return asset


@router.post("/license")
async def correct_license(
    request: Request,
    photo: LockedPhoto,
    db: Database,
    user: Editor,
    asset_id: uuid.UUID,
    license: Annotated[CreativeCommons, Form()],
) -> RedirectResponse:
    _ = gettext(request)
    asset = await _version(db, photo, asset_id)
    if not asset.made_by_project:
        raise HTTPException(404)
    await db.refresh(photo, ["use_permission"])
    if not derivatives_allowed(photo):
        raise HTTPException(403, _(NO_ALTERATIONS))
    choices = project_licenses(photo.rights_status, photo.license)
    if asset.license in choices.allowed:
        raise HTTPException(409)
    if license not in choices.allowed:
        raise HTTPException(422, _(INCOMPATIBLE_LICENSE))
    before = snapshot(asset)
    asset.license = license
    await record_activity(
        db,
        ActivityAction.UPDATED,
        asset,
        actor=user,
        before=before,
        municipality_id=photo.municipality_id,
    )
    flash(request, _("Version license updated."))
    await db.commit()
    return RedirectResponse(f"/photos/{photo.id}#version-{asset.id}", status_code=303)


@router.get("/review")
async def compare(
    request: Request, original: Original, db: Database, asset_id: uuid.UUID
) -> HTMLResponse:
    photo, source, _town = original
    asset = await _version(db, photo, asset_id)
    if asset.kind not in ALTERED:
        raise HTTPException(404)
    return templates.TemplateResponse(
        request,
        "admin/photo_review.html",
        {
            "photo": photo,
            "source": source,
            "version": asset,
            "kind": gettext(request)(KINDS[asset.kind]),
        },
        headers={"Cache-Control": PRIVATE_DEFAULT},
    )


@router.post("/review")
async def check_version(
    request: Request,
    photo: LockedPhoto,
    db: Database,
    user: Editor,
    asset_id: uuid.UUID,
    original_id: Annotated[uuid.UUID, Form()],
) -> RedirectResponse:
    _ = gettext(request)
    asset = await _version(db, photo, asset_id)
    if asset.kind not in ALTERED:
        raise HTTPException(404)
    # Both IDs must still match the pair on the comparison page.
    source = await version_for_photo(db, photo, original_id)
    if source.kind != ImageKind.ORIGINAL:
        raise HTTPException(409)
    if not user.display_name.strip() or (
        asset.kind == ImageKind.COLORIZED and asset.is_ai_generated is None
    ):
        raise HTTPException(422)
    await db.refresh(photo, ["use_permission"])
    if not derivatives_allowed(photo):
        raise HTTPException(403, _(NO_ALTERATIONS))
    before = snapshot(asset)
    asset.checked_against_original_by = user.id
    asset.checked_against_original_at = utc_now()
    await record_activity(
        db,
        ActivityAction.UPDATED,
        asset,
        actor=user,
        before=before,
        municipality_id=photo.municipality_id,
    )
    flash(request, _("Version checked against the original."))
    await db.commit()
    return RedirectResponse(f"/photos/{photo.id}#versions", status_code=303)


@router.get("/delete")
async def confirm_delete(
    request: Request, original: Original, db: Database, asset_id: uuid.UUID
) -> HTMLResponse:
    photo, _source, _town = original
    asset = await _version(db, photo, asset_id)
    _ = gettext(request)
    return confirmation_page(
        request,
        title=_("Delete version?"),
        message=_("This permanently deletes the selected version. The original stays unchanged."),
        details=[_(KINDS[asset.kind]), asset.credit or ""],
        action=f"/photos/{photo.id}/versions/{asset.id}/delete",
        confirm_label=_("Delete version"),
        cancel_url=f"/photos/{photo.id}#versions",
    )


@router.post("/delete")
async def delete_version(
    request: Request,
    photo: LockedPhoto,
    db: Database,
    user: Editor,
    asset_id: uuid.UUID,
    storage: StorageDep,
) -> RedirectResponse:
    _ = gettext(request)
    asset = await _version(db, photo, asset_id)
    if await db.get(PhotoMove, photo.id):
        raise HTTPException(409)
    town = await db.get_one(Municipality, photo.municipality_id)
    await record_activity(db, ActivityAction.DELETED, asset, actor=user, municipality_id=town.id)
    await db.delete(asset)
    files = storage.namespace(town.storage_key)
    retired = retire(db, files, asset.storage_key, asset.thumbnail_key)
    flash(request, _("Version deleted."))
    await db.commit()
    path = f"/photos/{photo.id}#versions"
    await remove_retired(db, storage, retired)
    return RedirectResponse(path, status_code=303)


@router.post("/move")
async def move_version(
    photo: LockedPhoto,
    db: Database,
    user: Editor,
    asset_id: uuid.UUID,
    direction: Annotated[Literal["up", "down"], Form()],
) -> RedirectResponse:
    versions = list(
        await db.scalars(
            select(ImageAsset)
            .where(ImageAsset.photograph_id == photo.id, ImageAsset.kind != ImageKind.ORIGINAL)
            .order_by(ImageAsset.sort_order, ImageAsset.id)
        )
    )
    index = next((i for i, asset in enumerate(versions) if asset.id == asset_id), None)
    if index is None:
        raise HTTPException(404)
    target = index + (-1 if direction == "up" else 1)
    if not 0 <= target < len(versions):
        raise HTTPException(409)
    versions.insert(target, versions.pop(index))
    for order, asset in enumerate(versions, 1):
        if asset.sort_order != order:
            before = snapshot(asset)
            asset.sort_order = order
            await record_activity(
                db,
                ActivityAction.UPDATED,
                asset,
                actor=user,
                before=before,
                municipality_id=photo.municipality_id,
            )
    await db.commit()
    return RedirectResponse(f"/photos/{photo.id}#version-{asset_id}", status_code=303)
