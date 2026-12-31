"""Publish a complete draft, or take a photo out of circulation."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from starlette.exceptions import HTTPException

from app.activity import record_activity, snapshot
from app.admin.photos import Database, Editor, Original
from app.admin.shell import confirmation_page, flash
from app.auth.authorization import scope_to_user
from app.db import utc_now
from app.hosts import SiteKind, site_route
from app.i18n import N_, gettext
from app.images.upload import WEBP
from app.models.activity import ActivityAction
from app.models.municipality import Municipality
from app.models.photo import (
    GeographicLocation,
    ImageAsset,
    ImageKind,
    PermissionBasis,
    Photograph,
    PhotoMove,
    PhotoStatus,
    derivatives_allowed,
)
from app.models.user import User
from app.storage import PRIVATE_DEFAULT, NamespaceStorage, NotFoundError, StorageDep
from app.templating import templates

router = APIRouter(prefix="/photos/{photo_id}", route_class=site_route(SiteKind.ADMIN))

ACTIONS = {
    PhotoStatus.PUBLISHED: (ActivityAction.PUBLISHED, N_("Photo published.")),
    PhotoStatus.UNPUBLISHED: (ActivityAction.UNPUBLISHED, N_("Photo unpublished.")),
    PhotoStatus.ARCHIVED: (ActivityAction.ARCHIVED, N_("Photo archived.")),
}


async def _locked_photo(photo_id: uuid.UUID, db: Database, user: Editor) -> Photograph:
    # Edits, placement, replacements and moves take this same lock first.
    query = select(Photograph).where(Photograph.id == photo_id).with_for_update()
    photo = await db.scalar(scope_to_user(query, user, Photograph.municipality_id))
    if photo is None:
        raise HTTPException(404)
    return photo


LockedPhoto = Annotated[Photograph, Depends(_locked_photo)]


async def _private_copy_ready(files: NamespaceStorage, asset: ImageAsset) -> bool:
    # Upload only saves the row after processing. The web worker needs this
    # private WebP, not a thumbnail or an already generated public copy.
    try:
        info = await files.head(asset.storage_key)
    except NotFoundError:
        return False
    return asset.mime_type == WEBP and info.size == asset.file_size


async def publication_problems(
    request: Request, db: Database, photo: Photograph, files: NamespaceStorage
) -> list[tuple[str, str]]:
    """Each problem and, where possible, the field that fixes it on this photo."""
    _ = gettext(request)
    problems: list[tuple[str, str]] = []
    if photo.archival_source_id is None:
        problems.append((_("Choose an archival source."), "edit#source"))
    if photo.rights_status is None:
        problems.append((_("Choose a rights status."), "edit#rights-status"))
    permission = photo.use_permission
    if permission is None or permission.basis is None:
        problems.append((_("Record the basis for showing this photo."), "edit#basis"))
    elif permission.basis == PermissionBasis.PERMISSION_GRANTED:
        if not (permission.granted_by or "").strip():
            problems.append((_("Enter who granted permission."), "edit#granted-by"))
        if permission.granted_on is None:
            problems.append((_("Enter the date permission was granted."), "edit#granted-on"))
    if photo.sharing_confirmed_by is None or photo.sharing_confirmed_at is None:
        problems.append((_("The uploader must confirm the right to share this photo."), ""))
    if not (photo.alt_text or "").strip():
        problems.append((_("Add alt text describing the photo."), "edit#alt-text"))
    location = await db.get(GeographicLocation, photo.id)
    if location is None or location.subject is None:
        problems.append((_("Place the subject on the map."), "placement"))

    moving = await db.get(PhotoMove, photo.id) is not None
    if moving:
        problems.append((_("Wait for the private files to finish moving."), ""))
    rows = await db.execute(
        select(ImageAsset, User.display_name)
        .outerjoin(User, User.id == ImageAsset.checked_against_original_by)
        .where(ImageAsset.photograph_id == photo.id)
        .order_by(ImageAsset.sort_order, ImageAsset.id)
    )
    versions = rows.all()
    if not any(asset.kind == ImageKind.ORIGINAL for asset, _name in versions):
        problems.append((_("This photo needs an original image."), ""))
    if not derivatives_allowed(photo) and any(
        asset.kind in (ImageKind.RESTORED, ImageKind.COLORIZED) for asset, _name in versions
    ):
        problems.append(
            (
                _("The rights or permission do not allow restored or colorized versions."),
                "edit#permission",
            )
        )
    for number, (asset, reviewer) in enumerate(versions, 1):
        if not asset.has_compatible_license(photo):
            problems.append(
                (
                    _("The license for image %(number)s is incompatible with the original.")
                    % {"number": number},
                    f"#version-{asset.id}",
                )
            )
        if not moving and not await _private_copy_ready(files, asset):
            problems.append(
                (
                    _("The private copy of image %(number)s is missing or incomplete.")
                    % {"number": number},
                    f"replace?version={asset.id}",
                )
            )
        colorized = asset.kind == ImageKind.COLORIZED
        if asset.kind == ImageKind.PRESENT_DAY and (
            not asset.capture_date
            or not (asset.credit or "").strip()
            or asset.rights_status is None
            or asset.sharing_confirmed_by is None
            or asset.sharing_confirmed_at is None
        ):
            problems.append(
                (
                    _(
                        "Record the date, credit, rights and sharing confirmation "
                        "for image %(number)s."
                    )
                    % {"number": number},
                    f"replace?version={asset.id}",
                )
            )
        if colorized and asset.is_ai_generated is None:
            problems.append(
                (
                    _("Label image %(number)s as an AI or non-AI color interpretation.")
                    % {"number": number},
                    f"replace?version={asset.id}",
                )
            )
        if asset.needs_review and (
            not (reviewer or "").strip() or asset.checked_against_original_at is None
        ):
            problems.append(
                (
                    _("A named reviewer must check image %(number)s against the original.")
                    % {"number": number},
                    f"versions/{asset.id}/review",
                )
            )
    return problems


async def _transition(
    request: Request,
    db: Database,
    user: Editor,
    photo: Photograph,
    target: PhotoStatus,
    storage: StorageDep,
) -> Response:
    if target not in photo.status.admin_transitions:
        raise HTTPException(409)
    path = f"/photos/{photo.id}"
    before = snapshot(photo)
    if target == PhotoStatus.PUBLISHED:
        await db.refresh(photo, ["use_permission"])
        town = await db.get_one(Municipality, photo.municipality_id)
        problems = await publication_problems(
            request, db, photo, storage.namespace(town.storage_key)
        )
        if problems:
            return templates.TemplateResponse(
                request,
                "admin/photo_publish.html",
                {"path": path, "problems": problems},
                headers={"Cache-Control": PRIVATE_DEFAULT},
                status_code=422,
            )
        photo.published_at = utc_now()
    elif photo.is_public:
        town = await db.get_one(
            Municipality, photo.municipality_id, with_for_update=True, populate_existing=True
        )
        if town.cover_photo_id == photo.id:
            previous = snapshot(town)
            town.cover_photo_id = None
            await record_activity(db, ActivityAction.UPDATED, town, actor=user, before=previous)
    photo.status = target
    action, message = ACTIONS[target]
    await record_activity(db, action, photo, actor=user, before=before)
    flash(request, gettext(request)(message))
    await db.commit()
    return RedirectResponse(path, status_code=303)


@router.post("/publish")
async def publish(
    request: Request, db: Database, user: Editor, photo: LockedPhoto, storage: StorageDep
) -> Response:
    return await _transition(request, db, user, photo, PhotoStatus.PUBLISHED, storage)


@router.get("/unpublish")
async def confirm_unpublish(request: Request, original: Original) -> HTMLResponse:
    photo, _asset, _town = original
    if PhotoStatus.UNPUBLISHED not in photo.status.admin_transitions:
        raise HTTPException(409)
    _ = gettext(request)
    return confirmation_page(
        request,
        title=_("Unpublish photo?"),
        message=_(
            "Visitors will lose access to this photo. Its private files and history will be kept."
        ),
        action=f"/photos/{photo.id}/unpublish",
        confirm_label=_("Unpublish photo"),
        cancel_url=f"/photos/{photo.id}",
    )


@router.post("/unpublish")
async def unpublish(
    request: Request, db: Database, user: Editor, photo: LockedPhoto, storage: StorageDep
) -> Response:
    return await _transition(request, db, user, photo, PhotoStatus.UNPUBLISHED, storage)


@router.get("/archive")
async def confirm_archive(request: Request, original: Original) -> HTMLResponse:
    photo, _asset, _town = original
    if PhotoStatus.ARCHIVED not in photo.status.admin_transitions:
        raise HTTPException(409)
    _ = gettext(request)
    return confirmation_page(
        request,
        title=_("Archive photo?"),
        message=_(
            "Archived photos cannot be published. The private files and history will be kept."
        ),
        action=f"/photos/{photo.id}/archive",
        confirm_label=_("Archive photo"),
        cancel_url=f"/photos/{photo.id}",
    )


@router.post("/archive")
async def archive(
    request: Request, db: Database, user: Editor, photo: LockedPhoto, storage: StorageDep
) -> Response:
    return await _transition(request, db, user, photo, PhotoStatus.ARCHIVED, storage)
