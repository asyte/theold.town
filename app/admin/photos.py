"""Browse photographs and upload originals and additional versions."""

import hashlib
import uuid
from contextlib import suppress
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only
from starlette.exceptions import HTTPException

from app.activity import record_activity, snapshot
from app.admin import photo_list
from app.admin.nav import NavItem, navigation
from app.admin.photo_form import BASES, LICENSES, RIGHTS, SCOPES, date_label, license_options
from app.admin.shell import confirmation_page, current_municipality_id, flash
from app.admin.version_form import KINDS, NO_ALTERATIONS, describe_version
from app.auth.authorization import (
    can_access_municipality,
    require_admin,
    require_user,
    scope_to_user,
)
from app.config import Settings, get_settings
from app.db import get_session, utc_now
from app.hosts import SiteKind, site_route
from app.i18n import N_, gettext
from app.images import ImageError
from app.images.jobs import update_web_images
from app.images.removals import remove_retired, retire
from app.images.upload import WEBP, FileTooLarge, store_image
from app.jobs import enqueue
from app.markdown import render_markdown
from app.models.activity import ActivityAction
from app.models.municipality import Municipality
from app.models.photo import (
    ALTERED,
    ArchivalSource,
    DerivativeStatus,
    ImageAsset,
    ImageKind,
    Photograph,
    PhotoMove,
    PhotoStatus,
    derivatives_allowed,
)
from app.models.user import User, UserRole
from app.rights import project_licenses
from app.storage import PRIVATE_DEFAULT, NamespaceStorage, NotFoundError, Storage, StorageDep
from app.templating import templates

router = APIRouter(prefix="/photos", route_class=site_route(SiteKind.ADMIN))
navigation.register(NavItem("photos", N_("Photos"), "/photos", municipality=True))

Database = Annotated[AsyncSession, Depends(get_session)]
Editor = Annotated[User, Depends(require_user)]
Config = Annotated[Settings, Depends(get_settings)]

RESIZE = N_(
    "This image is %(width)s\u00d7%(height)s px. It will be resized automatically to %(limit)s px "
    "on its longest side and may lose some detail. If the result looks bad, resize the image "
    "yourself and upload it again."
)


def _resized(asset: ImageAsset) -> bool:
    return max(asset.received_width, asset.received_height) > max(
        asset.stored_width, asset.stored_height
    )


async def _original(
    photo_id: uuid.UUID, db: Database, user: Editor
) -> tuple[Photograph, ImageAsset, Municipality]:
    statement = (
        select(Photograph, ImageAsset, Municipality)
        .join(ImageAsset, ImageAsset.photograph_id == Photograph.id)
        .join(Municipality, Municipality.id == Photograph.municipality_id)
        .where(Photograph.id == photo_id, ImageAsset.kind == ImageKind.ORIGINAL)
    )
    row = (
        await db.execute(scope_to_user(statement, user, Photograph.municipality_id))
    ).one_or_none()
    if row is None:
        raise HTTPException(404)
    return row[0], row[1], row[2]


Original = Annotated[tuple[Photograph, ImageAsset, Municipality], Depends(_original)]


def _form(
    request: Request,
    settings: Settings,
    *,
    photo: Photograph | None = None,
    kind: ImageKind = ImageKind.ORIGINAL,
    replace: ImageAsset | None = None,
    town: Municipality | None = None,
) -> HTMLResponse:
    _ = gettext(request)
    choices = [(str(choice.id), choice.label) for choice in request.state.municipalities]
    project = (
        project_licenses(photo.rights_status, photo.license, settings.derivative_license)
        if photo and kind in ALTERED
        else None
    )
    return templates.TemplateResponse(
        request,
        "admin/photo_upload.html",
        {
            "choices": [("", _("Choose a municipality")), *choices],
            "selected": current_municipality_id(request),
            "town": town,
            "replace": replace,
            "photo": photo,
            "kind": kind,
            "kind_label": _(KINDS[kind]) if kind in KINDS else None,
            "rights": [("", _("Choose a rights status")), *((k, _(v)) for k, v in RIGHTS.items())],
            "licenses": [("", _("Choose a license")), *license_options(request).items()],
            "license_labels": LICENSES,
            "project": project,
            "edge": settings.max_image_edge,
            "max_bytes": settings.max_image_bytes,
            "resize": _(RESIZE),
        },
        headers={"Cache-Control": PRIVATE_DEFAULT},
    )


@router.get("")
async def photos(request: Request, db: Database, user: Editor) -> HTMLResponse:
    return await photo_list.page(request, db, user)


@router.get("/new")
async def new_photo(request: Request, user: Editor, settings: Config) -> HTMLResponse:
    return _form(request, settings)


@router.get("/{photo_id}/preview", dependencies=[Depends(require_admin)])
async def preview(request: Request, original: Original, db: Database) -> HTMLResponse:
    photo, asset, town = original
    if photo.status != PhotoStatus.DRAFT:
        raise HTTPException(404)
    source = await db.scalar(
        select(ArchivalSource.name).where(
            ArchivalSource.id == photo.archival_source_id,
            or_(
                ArchivalSource.municipality_id.is_(None), ArchivalSource.municipality_id == town.id
            ),
        )
    )
    _ = gettext(request)
    return templates.TemplateResponse(
        request,
        "admin/photo_preview.html",
        {
            "photo": photo,
            "asset": asset,
            "town": town,
            "date": date_label(request, photo),
            "source": source,
            "rights": _(RIGHTS[photo.rights_status]) if photo.rights_status else None,
            "license_labels": LICENSES,
            "text": await anyio.to_thread.run_sync(render_markdown, photo.text or ""),
            "image_url": f"/photos/{photo.id}/original",
        },
        headers={"Cache-Control": PRIVATE_DEFAULT, "X-Robots-Tag": "noindex"},
    )


@router.get("/{photo_id}")
async def photo_detail(request: Request, original: Original, db: Database) -> HTMLResponse:
    photo, asset, town = original
    _ = gettext(request)
    await db.refresh(photo, ["use_permission"])
    permission = photo.use_permission if photo.status != PhotoStatus.DRAFT else None
    if permission:
        await db.refresh(permission, ["documents"])
    versions = await db.execute(
        select(ImageAsset, User.display_name, ImageAsset.review_allows_publication())
        .outerjoin(User, User.id == ImageAsset.checked_against_original_by)
        .where(ImageAsset.photograph_id == photo.id, ImageAsset.kind != ImageKind.ORIGINAL)
        .order_by(ImageAsset.sort_order, ImageAsset.id)
    )
    project = project_licenses(photo.rights_status, photo.license)
    warning = None
    if photo.status == PhotoStatus.DRAFT and _resized(asset):
        warning = _(RESIZE) % {
            "width": asset.received_width,
            "height": asset.received_height,
            "limit": max(asset.stored_width, asset.stored_height),
        }
    return templates.TemplateResponse(
        request,
        "admin/photo_detail.html",
        {
            "photo": photo,
            "asset": asset,
            "town": town,
            "warning": warning,
            "permission": permission,
            "basis": _(BASES[permission.basis]) if permission and permission.basis else None,
            "scope": _(SCOPES[permission.scope]) if permission and permission.scope else None,
            "versions": versions.all(),
            "project": project,
            "compatible": [(k, _(v)) for k, v in LICENSES.items() if k in project.allowed],
            "kinds": {key: _(label) for key, label in KINDS.items()},
            "rights": {key: _(label) for key, label in RIGHTS.items()},
            "license_labels": LICENSES,
            "blocked": None if derivatives_allowed(photo) else _(NO_ALTERATIONS),
            "moving": await db.get(PhotoMove, photo.id) is not None,
            "transitions": photo.status.admin_transitions,
            "is_admin": request.state.user.role is UserRole.ADMIN,
        },
        headers={"Cache-Control": PRIVATE_DEFAULT},
    )


@router.post("/{photo_id}/regenerate")
async def regenerate(
    request: Request, photo_id: uuid.UUID, db: Database, user: Editor
) -> RedirectResponse:
    statement = (
        select(Photograph).where(Photograph.id == photo_id, Photograph.is_public).with_for_update()
    )
    photo = await db.scalar(scope_to_user(statement, user, Photograph.municipality_id))
    if photo is None:
        raise HTTPException(404)
    assets = await db.scalars(
        select(ImageAsset)
        .join(Photograph)
        .where(ImageAsset.photograph_id == photo.id, ImageAsset.can_publish())
    )
    for asset in assets:
        asset.derivative_status = DerivativeStatus.PENDING
        enqueue(update_web_images, str(asset.id), session=db)
    _ = gettext(request)
    flash(request, _("Web copies queued for regeneration."))
    await db.commit()
    return RedirectResponse(f"/photos/{photo.id}", status_code=303)


async def private_files(
    db: AsyncSession, storage: Storage, photo_id: uuid.UUID, namespace: str, key: str
) -> NamespaceStorage:
    """The caller checks current ownership, even while files are in the previous folder."""
    files = storage.namespace(namespace)
    if await files.exists(key):
        return files
    move = await db.get(PhotoMove, photo_id)
    if move:
        previous = storage.namespace(move.source)
        if await previous.exists(key):
            return previous
    # A worker can finish between checking the target and reading the move.
    if await files.exists(key):
        return files
    raise HTTPException(404)


@router.get("/{photo_id}/original", response_class=StreamingResponse)
@router.get("/{photo_id}/thumbnail", response_class=StreamingResponse)
async def private_image(
    request: Request,
    photo_id: uuid.UUID,
    user: Editor,
    storage: StorageDep,
    db: Database,
    download: bool = False,
    version: uuid.UUID | None = None,
) -> StreamingResponse:
    thumbnail = request.url.path.endswith("/thumbnail")
    key_field = ImageAsset.photograph_id if thumbnail else ImageAsset.storage_key
    statement = (
        select(ImageAsset, Municipality.storage_key)
        .join(Photograph, Photograph.id == ImageAsset.photograph_id)
        .join(Municipality, Municipality.id == Photograph.municipality_id)
        .where(Photograph.id == photo_id)
        .options(load_only(ImageAsset.id, key_field, raiseload=True))
    )
    if version is None:
        statement = statement.where(ImageAsset.kind == ImageKind.ORIGINAL)
    else:
        # As on the detail page, a version is accessible only with an original.
        has_original = (
            select(ImageAsset.id)
            .where(ImageAsset.photograph_id == Photograph.id, ImageAsset.kind == ImageKind.ORIGINAL)
            .correlate(Photograph)
            .exists()
        )
        statement = statement.where(ImageAsset.id == version, has_original)
    row = (
        await db.execute(scope_to_user(statement, user, Photograph.municipality_id))
    ).one_or_none()
    if row is None:
        raise HTTPException(404)
    asset, namespace = row
    key = asset.thumbnail_key if thumbnail else asset.storage_key
    files = await private_files(db, storage, photo_id, namespace, key)
    headers = {"Cache-Control": PRIVATE_DEFAULT, "X-Robots-Tag": "noindex"}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="{asset.id}.webp"'
    return StreamingResponse(files.stream(key), media_type=WEBP, headers=headers)


async def version_for_photo(db: Database, photo: Photograph, asset_id: uuid.UUID) -> ImageAsset:
    asset = await db.scalar(
        select(ImageAsset).where(ImageAsset.id == asset_id, ImageAsset.photograph_id == photo.id)
    )
    if asset is None:
        raise HTTPException(404)
    return asset


@router.get("/{photo_id}/versions/new")
async def version_form(
    request: Request, settings: Config, original: Original, kind: ImageKind, db: Database
) -> HTMLResponse:
    photo, _asset, town = original
    if kind not in KINDS:
        raise HTTPException(404)
    await db.refresh(photo, ["use_permission"])
    if kind in ALTERED and not derivatives_allowed(photo):
        raise HTTPException(403, gettext(request)(NO_ALTERATIONS))
    return _form(request, settings, photo=photo, kind=kind, town=town)


@router.get("/{photo_id}/replace")
async def confirm_replace(
    request: Request, original: Original, db: Database, version: uuid.UUID | None = None
) -> HTMLResponse:
    photo, asset, _town = original
    _ = gettext(request)
    if version:
        asset = await version_for_photo(db, photo, version)
    message = (
        _(
            "Uploading a new original deletes the current file and clears all restoration "
            "and colorization checks. Only upload an unaltered original."
        )
        if asset.kind == ImageKind.ORIGINAL
        else _(
            "Uploading a replacement deletes this file and clears its review. "
            "The original stays unchanged."
        )
    )
    return confirmation_page(
        request,
        title=_("Replace image?"),
        message=message,
        action=f"/photos/{photo.id}/replace",
        confirm_label=_("Choose replacement"),
        cancel_url=f"/photos/{photo.id}",
        fields={"asset_id": str(asset.id)},
    )


@router.post("/{photo_id}/replace")
async def replacement_form(
    request: Request,
    settings: Config,
    original: Original,
    db: Database,
    asset_id: Annotated[uuid.UUID, Form()],
) -> HTMLResponse:
    photo, _asset, town = original
    asset = await version_for_photo(db, photo, asset_id)
    return _form(request, settings, photo=photo, replace=asset, kind=asset.kind, town=town)


async def _attach_version(
    request: Request,
    settings: Settings,
    db: Database,
    user: Editor,
    town: Municipality,
    files: NamespaceStorage,
    asset: ImageAsset,
    replace: uuid.UUID | None,
) -> tuple[Photograph, ImageAsset | None]:
    """Recheck ownership and rights under the publication lock after streaming."""
    photo = await db.scalar(
        select(Photograph)
        .where(Photograph.id == asset.photograph_id, Photograph.municipality_id == town.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if photo is None or await db.get(PhotoMove, photo.id) is not None:
        raise ImageError(N_("This photo has moved or is moving. Reload it and try again."))
    if asset.kind in ALTERED:
        await db.refresh(photo, ["use_permission"])
        if not derivatives_allowed(photo):
            raise ImageError(NO_ALTERATIONS)
    if asset.kind != ImageKind.ORIGINAL:
        describe_version(request, asset, photo, settings)
        asset.sharing_confirmed_by = user.id
        asset.sharing_confirmed_at = utc_now()
    versions = list(
        await db.scalars(
            select(ImageAsset)
            .where(ImageAsset.photograph_id == photo.id)
            .execution_options(populate_existing=True)
        )
    )
    if not any(v.kind == ImageKind.ORIGINAL for v in versions):
        raise HTTPException(409)
    if not replace:
        asset.sort_order = max(v.sort_order for v in versions) + 1
        return photo, None
    old = next((v for v in versions if v.id == replace and v.kind == asset.kind), None)
    if old is None:
        raise HTTPException(409)
    asset.sort_order = old.sort_order
    if asset.kind == ImageKind.ORIGINAL:
        altered = [v for v in versions if v.kind in ALTERED]
        for version in altered:
            # A thumbnail missing during migration may have since been restored.
            if version.thumbnail_checksum is None:
                with suppress(NotFoundError):
                    data = await files.get(version.thumbnail_key)
                    version.thumbnail_checksum = hashlib.sha256(data).hexdigest()
            if version.matches_upload(asset.checksum):
                raise ImageError(N_("A restored or colorized image cannot replace the original."))
        for version in altered:
            if version.checked_against_original_at:
                before = snapshot(version)
                version.checked_against_original_at = None
                version.checked_against_original_by = None
                await record_activity(
                    db,
                    ActivityAction.UPDATED,
                    version,
                    actor=user,
                    before=before,
                    municipality_id=town.id,
                )
    await record_activity(db, ActivityAction.DELETED, old, actor=user, municipality_id=town.id)
    await db.delete(old)
    await db.flush()  # Release the unique original slot before inserting its replacement.
    return photo, old


@router.post("")
async def upload(
    request: Request,
    db: Database,
    user: Editor,
    storage: StorageDep,
    settings: Config,
    municipality: uuid.UUID | None = None,
    replace: uuid.UUID | None = None,
    photo_id: uuid.UUID | None = None,
    kind: ImageKind = ImageKind.ORIGINAL,
) -> Response:
    """Check access before reading the unmodified file sent by the upload form."""
    _ = gettext(request)
    if request.headers.get("X-Sharing-Confirmed") != "1":
        return JSONResponse(_("Confirm that you have the right to share this photo."), 422)
    town_id = municipality or current_municipality_id(request)
    if town_id is None:
        return JSONResponse(_("Choose a municipality."), 422)
    if not can_access_municipality(user, town_id):
        raise HTTPException(404)
    town = await db.get(Municipality, town_id)
    if town is None:
        raise HTTPException(404)
    if replace:
        target = await db.scalar(
            select(ImageAsset.photograph_id).where(
                ImageAsset.id == replace, ImageAsset.kind == kind
            )
        )
        if target is None or (photo_id and target != photo_id):
            raise HTTPException(404)
        photo_id = target
    elif (photo_id is None) != (kind == ImageKind.ORIGINAL):
        # Only a new photograph can receive an original without a replacement ID.
        raise HTTPException(422)
    if photo_id and not await db.scalar(
        select(Photograph.id).where(
            Photograph.id == photo_id, Photograph.municipality_id == town_id
        )
    ):
        raise HTTPException(404)
    # Return the connection to the pool while the file streams and the image is processed.
    await db.commit()
    files = storage.namespace(town.storage_key)
    old = None
    retired = []
    try:
        async with store_image(
            request.stream(), photo_id or uuid.uuid4(), files, settings, kind
        ) as asset:
            if photo_id:
                photo, old = await _attach_version(
                    request, settings, db, user, town, files, asset, replace
                )
                if old:
                    retired = retire(db, files, old.storage_key, old.thumbnail_key)
            else:
                photo = Photograph(
                    id=asset.photograph_id, municipality_id=town_id, created_by=user.id
                )
            duplicate = await db.scalar(
                select(ImageAsset.id)
                .join(Photograph)
                .where(Photograph.municipality_id == town_id, ImageAsset.checksum == asset.checksum)
                .limit(1)
            )
            if kind == ImageKind.ORIGINAL:
                photo.sharing_confirmed_by = user.id
                photo.sharing_confirmed_at = utc_now()
                db.add(photo)
                await record_activity(db, ActivityAction.UPLOADED, photo, actor=user)
            db.add(asset)
            if photo_id:
                await record_activity(
                    db, ActivityAction.UPLOADED, asset, actor=user, municipality_id=town_id
                )
            message = _("Version added.") if photo_id else _("Photo saved as a draft.")
            flash(request, _("Image replaced.") if old else message)
            if duplicate:
                flash(request, _("This exact file is already in this municipality."), "info")
            await db.commit()
    except FileTooLarge:
        return JSONResponse(_("This file is too large. Choose a smaller file."), 413)
    except ImageError as exc:
        return JSONResponse(_(str(exc)), 422)
    location = f"/photos/{photo.id}"
    await remove_retired(db, storage, retired)
    # fetch follows a 303 itself, consuming the flash before the browser navigates.
    if request.headers.get("Accept") == "application/json":
        return JSONResponse({"location": location}, 201, headers={"Location": location})
    return RedirectResponse(location, status_code=303)
