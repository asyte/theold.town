"""Browse photographs, upload an original and review the private result."""

import uuid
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
from starlette.exceptions import HTTPException

from app.activity import record_activity
from app.admin import photo_list
from app.admin.nav import NavItem, navigation
from app.admin.photo_form import RIGHTS, date_label
from app.admin.shell import confirmation_page, current_municipality_id, flash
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
from app.images.upload import WEBP, FileTooLarge, discard, store_original
from app.jobs import enqueue
from app.markdown import render_markdown
from app.models.activity import ActivityAction
from app.models.municipality import Municipality
from app.models.photo import (
    ArchivalSource,
    DerivativeStatus,
    ImageAsset,
    ImageKind,
    Photograph,
    PhotoMove,
    PhotoStatus,
)
from app.models.user import User, UserRole
from app.storage import PRIVATE_DEFAULT, NamespaceStorage, Storage, StorageDep
from app.templating import templates

router = APIRouter(prefix="/photos", route_class=site_route(SiteKind.ADMIN))
navigation.register(NavItem("photos", N_("Photos"), "/photos"))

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
    replace: ImageAsset | None = None,
    town: Municipality | None = None,
) -> HTMLResponse:
    _ = gettext(request)
    choices = [(str(choice.id), choice.name) for choice in request.state.municipalities]
    return templates.TemplateResponse(
        request,
        "admin/photo_upload.html",
        {
            "choices": [("", _("Choose a municipality")), *choices],
            "selected": current_municipality_id(request),
            "town": town,
            "replace": replace,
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
            "text": await anyio.to_thread.run_sync(render_markdown, photo.text or ""),
            "image_url": f"/photos/{photo.id}/original",
        },
        headers={"Cache-Control": PRIVATE_DEFAULT, "X-Robots-Tag": "noindex"},
    )


@router.get("/{photo_id}")
async def photo_detail(request: Request, original: Original, db: Database) -> HTMLResponse:
    photo, asset, town = original
    _ = gettext(request)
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
    assets = await db.scalars(select(ImageAsset).where(ImageAsset.photograph_id == photo.id))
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


@router.get("/{photo_id}/original")
@router.get("/{photo_id}/thumbnail")
async def private_image(
    request: Request,
    original: Original,
    storage: StorageDep,
    db: Database,
    download: bool = False,
    version: uuid.UUID | None = None,
) -> StreamingResponse:
    photo, asset, town = original
    if version is not None:
        selected = await db.scalar(
            select(ImageAsset).where(ImageAsset.id == version, ImageAsset.photograph_id == photo.id)
        )
        if selected is None:
            raise HTTPException(404)
        asset = selected
    key = asset.thumbnail_key if request.url.path.endswith("/thumbnail") else asset.storage_key
    files = await private_files(db, storage, photo.id, town.storage_key, key)
    headers = {"Cache-Control": PRIVATE_DEFAULT, "X-Robots-Tag": "noindex"}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="{asset.id}.webp"'
    return StreamingResponse(files.stream(key), media_type=WEBP, headers=headers)


@router.get("/{photo_id}/replace")
async def confirm_replace(request: Request, original: Original) -> HTMLResponse:
    photo, asset, _town = original
    _ = gettext(request)
    if photo.status != PhotoStatus.DRAFT or not _resized(asset):
        raise HTTPException(404)
    return confirmation_page(
        request,
        title=_("Replace image?"),
        message=_("Uploading a new original will delete the current image from this draft."),
        action=f"/photos/{photo.id}/replace",
        confirm_label=_("Choose replacement"),
        cancel_url=f"/photos/{photo.id}",
        fields={"asset_id": str(asset.id)},
    )


@router.post("/{photo_id}/replace")
async def replacement_form(
    request: Request, settings: Config, original: Original, asset_id: Annotated[uuid.UUID, Form()]
) -> HTMLResponse:
    photo, asset, town = original
    if photo.status != PhotoStatus.DRAFT or not _resized(asset) or asset.id != asset_id:
        raise HTTPException(409)
    return _form(request, settings, replace=asset, town=town)


@router.post("")
async def upload(
    request: Request,
    db: Database,
    user: Editor,
    storage: StorageDep,
    settings: Config,
    municipality: uuid.UUID | None = None,
    replace: uuid.UUID | None = None,
) -> Response:
    """The script sends the unmodified File as the body, with CSRF and confirmation
    in headers. Check access before reading any of the scan.
    """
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
    files = storage.namespace(town.storage_key)
    old = None
    if replace is None:
        photo = Photograph(id=uuid.uuid4(), municipality_id=town_id, created_by=user.id)
    else:
        old = await db.get(ImageAsset, replace)
        if old is None or old.kind != ImageKind.ORIGINAL or not _resized(old):
            raise HTTPException(404)
        photo = await db.get_one(Photograph, old.photograph_id)
        if photo.municipality_id != town_id or photo.status != PhotoStatus.DRAFT:
            raise HTTPException(404)
    try:
        async with store_original(request.stream(), photo.id, files, settings) as asset:
            if old:
                # An older tab must never replace a newer upload. M1.036 handles
                # replacement when the photo has other versions.
                current = await db.scalar(
                    select(Photograph.id)
                    .where(
                        Photograph.id == photo.id,
                        Photograph.municipality_id == town_id,
                        Photograph.status == PhotoStatus.DRAFT,
                    )
                    .with_for_update()
                )
                versions = await db.scalars(
                    select(ImageAsset.id).where(ImageAsset.photograph_id == photo.id)
                )
                if current is None or list(versions) != [old.id]:
                    raise HTTPException(409)
                if await db.get(PhotoMove, photo.id):
                    raise HTTPException(409)
                await db.delete(old)
                await db.flush()
            duplicate = await db.scalar(
                select(ImageAsset.id)
                .join(Photograph)
                .where(Photograph.municipality_id == town_id, ImageAsset.checksum == asset.checksum)
                .limit(1)
            )
            photo.sharing_confirmed_by = user.id
            photo.sharing_confirmed_at = utc_now()
            db.add(photo)
            await record_activity(db, ActivityAction.UPLOADED, photo, actor=user)
            db.add(asset)
            flash(request, _("Image replaced.") if old else _("Photo saved as a draft."))
            if duplicate:
                flash(request, _("This exact file is already in this municipality."), "info")
            await db.commit()
    except FileTooLarge:
        return JSONResponse(_("This file is too large. Choose a smaller file."), 413)
    except ImageError as exc:
        return JSONResponse(_(str(exc)), 422)
    if old:
        await discard(files, old)
    location = f"/photos/{photo.id}"
    # fetch follows a 303 itself, consuming the flash before the browser navigates.
    if request.headers.get("Accept") == "application/json":
        return JSONResponse({"location": location}, 201, headers={"Location": location})
    return RedirectResponse(location, status_code=303)
