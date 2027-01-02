"""Edit a draft and its private permission record in one transaction."""

import hashlib
import json
import uuid
from datetime import date
from typing import Annotated
from urllib.parse import quote

import anyio
from fastapi import APIRouter, Form, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload
from starlette.datastructures import FormData, UploadFile
from starlette.exceptions import HTTPException

from app.activity import record_activity, snapshot
from app.admin import photo_form as fields
from app.admin.photos import Database, Editor, private_files
from app.admin.shell import flash
from app.auth.authorization import scope_to_user
from app.db import utc_now
from app.hosts import SiteKind, site_route
from app.i18n import N_, gettext
from app.images.jobs import move_photo
from app.images.removals import discard, remove_retired, retire
from app.jobs import enqueue
from app.markdown import render_markdown
from app.models.activity import ActivityAction
from app.models.municipality import Municipality
from app.models.photo import (
    ArchivalSource,
    DatePrecision,
    PermissionBasis,
    PermissionDocument,
    PermissionScope,
    Photograph,
    PhotoMove,
    PhotoStatus,
    SubjectStatus,
    UsePermission,
)
from app.models.user import UserRole
from app.rights import CreativeCommons, RightsStatus
from app.storage import PRIVATE_DEFAULT, StorageDep
from app.templating import templates

router = APIRouter(prefix="/photos/{photo_id}", route_class=site_route(SiteKind.ADMIN))
PRIVATE = {"Cache-Control": PRIVATE_DEFAULT}
DOCUMENT_LIMIT = 10 * 1024 * 1024
BINARY = "application/octet-stream"


async def _draft(
    db: Database, user: Editor, photo_id: uuid.UUID, *, lock: bool = False
) -> Photograph:
    query = (
        select(Photograph)
        .where(Photograph.id == photo_id, Photograph.status == PhotoStatus.DRAFT)
        .options(selectinload(Photograph.use_permission).selectinload(UsePermission.documents))
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    photo = await db.scalar(scope_to_user(query, user, Photograph.municipality_id))
    if photo is None:
        raise HTTPException(404)
    return photo


async def _sources(
    db: Database, photo: Photograph, *, only: uuid.UUID | None = None
) -> dict[str, ArchivalSource]:
    query = (
        select(ArchivalSource)
        .where(
            or_(
                ArchivalSource.municipality_id.is_(None),
                ArchivalSource.municipality_id == photo.municipality_id,
            )
        )
        .order_by(ArchivalSource.name, ArchivalSource.identifier)
    )
    if only is not None:
        query = query.where(ArchivalSource.id == only)
    return {str(source.id): source for source in await db.scalars(query)}


def _revision(photo: Photograph, values: dict[str, str]) -> str:
    # Permission edits and document changes need not touch the photograph row.
    permission = photo.use_permission
    documents = sorted(str(doc.id) for doc in permission.documents) if permission else []
    state = [str(photo.id), photo.updated_at.isoformat(), values, documents]
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def _source_label(source: ArchivalSource) -> str:
    return " · ".join(filter(None, [source.name, source.collection, source.identifier]))


def _page(
    request: Request,
    photo: Photograph,
    sources: dict[str, ArchivalSource],
    values: dict[str, str],
    revision: str | None,
    errors: dict[str, str],
    removed: set[str] | None = None,
    *,
    status_code: int = 200,
) -> HTMLResponse:
    _ = gettext(request)
    options = [(key, _source_label(source)) for key, source in sources.items()]
    return templates.TemplateResponse(
        request,
        "admin/photo_edit.html",
        {
            "photo": photo,
            "revision": revision,
            "source_key": values.get("source_key") or str(uuid.uuid4()),
            "form": values,
            "errors": {key: _(message) for key, message in errors.items()},
            "is_admin": request.state.user.role == UserRole.ADMIN,
            "towns": [(str(t.id), t.label) for t in request.state.municipalities],
            "sources": [("", _("No source selected")), *options, ("new", _("Add a new source"))],
            "dates": [(k, _(v)) for k, v in fields.DATES.items()],
            "subject_statuses": [(k, _(v)) for k, v in fields.SUBJECT_STATUSES.items()],
            "rights": [("", _("Not recorded")), *((k, _(v)) for k, v in fields.RIGHTS.items())],
            "licenses": [("", _("Choose a license")), *fields.license_options(request).items()],
            "bases": [("", _("Not recorded")), *((k, _(v)) for k, v in fields.BASES.items())],
            "scopes": [("", _("Not recorded")), *((k, _(v)) for k, v in fields.SCOPES.items())],
            "documents": photo.use_permission.documents if photo.use_permission else [],
            "limit": DOCUMENT_LIMIT,
            "removed": removed or set(),
        },
        headers=PRIVATE,
        status_code=status_code,
    )


@router.get("/edit")
async def edit(request: Request, photo_id: uuid.UUID, db: Database, user: Editor) -> HTMLResponse:
    photo = await _draft(db, user, photo_id)
    values = fields.initial_values(photo)
    return _page(request, photo, await _sources(db, photo), values, _revision(photo, values), {})


@router.post("/preview")
async def preview(
    photo_id: uuid.UUID, db: Database, user: Editor, text: Annotated[str, Form()] = ""
) -> HTMLResponse:
    query = select(Photograph.id).where(
        Photograph.id == photo_id, Photograph.status == PhotoStatus.DRAFT
    )
    if await db.scalar(scope_to_user(query, user, Photograph.municipality_id)) is None:
        raise HTTPException(404)
    return HTMLResponse(await anyio.to_thread.run_sync(render_markdown, text), headers=PRIVATE)


@router.get("/documents/{document_id}", response_class=StreamingResponse)
async def download(
    photo_id: uuid.UUID, document_id: uuid.UUID, db: Database, user: Editor, storage: StorageDep
) -> StreamingResponse:
    query = (
        select(PermissionDocument, Municipality.storage_key)
        .join(Photograph, Photograph.id == PermissionDocument.photograph_id)
        .join(Municipality, Municipality.id == Photograph.municipality_id)
        .where(Photograph.id == photo_id, PermissionDocument.id == document_id)
    )
    row = (await db.execute(scope_to_user(query, user, Photograph.municipality_id))).one_or_none()
    if row is None:
        raise HTTPException(404)
    document, namespace = row
    files = await private_files(db, storage, photo_id, namespace, document.storage_key)
    filename = quote(document.filename, safe="")
    return StreamingResponse(
        files.stream(document.storage_key),
        media_type=BINARY,
        headers={
            **PRIVATE,
            "X-Robots-Tag": "noindex",
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
        },
    )


def _inline_id(user: Editor, photo: Photograph, values: dict[str, str]) -> uuid.UUID:
    # A random key per editor page lets the author keep filling in this one
    # new source across pauses. Never accept an existing source ID for editing.
    key = values["source_key"]
    return uuid.uuid5(photo.id, f"{user.id}:{photo.municipality_id}:{key}")


def _matches_saved(
    user: Editor,
    photo: Photograph,
    sources: dict[str, ArchivalSource],
    values: dict[str, str],
    data: FormData,
) -> bool:
    """After a lost response, acknowledge only a complete match, without writing."""
    if not {"source", "date_mode", "date_start", "date_end", "license"} <= data.keys():
        return False
    current = fields.initial_values(photo)
    for key in (*fields.PHOTO_FIELDS, *fields.PERMISSION_FIELDS, "rights_status", "subject_status"):
        if key not in data or values[key] != current.get(key, ""):
            return False
    if photo.license and values.get("license") != photo.license:
        return False
    errors: dict[str, str] = {}
    if fields.parse_date(values, errors) != (
        photo.date_start,
        photo.date_end,
        photo.date_precision,
    ):
        return False
    if errors or (photo.date_start and bool(values["date_is_estimate"]) != photo.date_is_estimate):
        return False
    docs = photo.use_permission.documents if photo.use_permission else []
    if {str(d.id) for d in docs} != set(data.getlist("existing_document")):
        return False
    if values["source"] != "new":
        return values["source"] == current["source"]
    source = sources.get(current["source"])
    return (
        source is not None
        and source.id == _inline_id(user, photo, values)
        and all(
            getattr(source, key) == (values.get("source_" + key) or None)
            for key in fields.SOURCE_FIELDS
        )
    )


class _SharedSource(Exception):
    def __init__(self, source: ArchivalSource) -> None:
        self.source = source


async def _continue_source(
    db: Database,
    user: Editor,
    photo: Photograph,
    source: ArchivalSource,
    data: dict[str, str | None],
) -> uuid.UUID:
    if all(getattr(source, k) == v for k, v in data.items()):
        return source.id
    # Another editor could have picked it since the first pause. Lock against
    # new references and never change a shared source through this editor.
    await db.refresh(source, with_for_update=True)
    shared = await db.scalar(
        select(Photograph.id)
        .where(Photograph.archival_source_id == source.id, Photograph.id != photo.id)
        .limit(1)
    )
    if shared or source.municipality_id != photo.municipality_id:
        raise _SharedSource(source)
    before = snapshot(source)
    for key, value in data.items():
        setattr(source, key, value)
    photo.updated_at = utc_now()
    await record_activity(db, ActivityAction.UPDATED, source, actor=user, before=before)
    return source.id


async def _source(
    db: Database,
    user: Editor,
    photo: Photograph,
    values: dict[str, str],
    sources: dict[str, ArchivalSource],
    town_id: uuid.UUID,
) -> uuid.UUID | None:
    choice = values["source"]
    if not choice:
        return None
    source_id = None
    if choice == "new":
        data = {key: values.get("source_" + key) or None for key in fields.SOURCE_FIELDS}
        if town_id == photo.municipality_id and values.get("source_key"):
            source_id = _inline_id(user, photo, values)
            if str(source_id) in sources:
                return await _continue_source(db, user, photo, sources[str(source_id)], data)
    else:
        source = sources[choice]
        if source.municipality_id in (None, town_id):
            return source.id
        # A move must neither expose a different town's source nor detach it
        # from that town's other photos. Keep a local copy of its provenance.
        data = {key: getattr(source, key) for key in fields.SOURCE_FIELDS}
    created = ArchivalSource(id=source_id, municipality_id=town_id, **data)
    db.add(created)
    await record_activity(db, ActivityAction.CREATED, created, actor=user)
    return created.id


async def _permission(
    db: Database,
    user: Editor,
    photo: Photograph,
    values: dict[str, str],
    uploads: list[UploadFile],
    removed: set[str],
) -> tuple[list[PermissionDocument], list[str]]:
    permission = photo.use_permission
    old = snapshot(permission) if permission else None
    if not permission:
        if not uploads and not any(values.get(key) for key in fields.PERMISSION_FIELDS):
            return [], []
        permission = UsePermission(photograph_id=photo.id, documents=[])
        photo.use_permission = permission
    permission.basis = PermissionBasis(values["basis"]) if values.get("basis") else None
    permission.scope = PermissionScope(values["scope"]) if values.get("scope") else None
    permission.granted_by = values.get("granted_by") or None
    permission.granted_on = (
        date.fromisoformat(values["granted_on"]) if values.get("granted_on") else None
    )
    permission.notes = values.get("notes") or None
    town_id = photo.municipality_id
    if not old or db.is_modified(permission, include_collections=False):
        permission.recorded_by = user.id
        permission.recorded_at = utc_now()
        await record_activity(
            db,
            ActivityAction.UPDATED if old else ActivityAction.CREATED,
            permission,
            actor=user,
            before=old,
            municipality_id=town_id,
        )

    deleted = []
    for doc in list(permission.documents):
        if str(doc.id) in removed:
            deleted.append(doc.storage_key)
            await record_activity(
                db, ActivityAction.DELETED, doc, actor=user, municipality_id=town_id
            )
            permission.documents.remove(doc)
    added = []
    for upload in uploads:
        name = (upload.filename or "").replace("\\", "/").split("/")[-1]
        doc = PermissionDocument(photograph_id=photo.id, filename=name)
        permission.documents.append(doc)
        await record_activity(db, ActivityAction.UPLOADED, doc, actor=user, municipality_id=town_id)
        added.append(doc)
    return added, deleted


@router.post("/edit")
async def save(
    request: Request,
    photo_id: uuid.UUID,
    db: Database,
    user: Editor,
    storage: StorageDep,
) -> Response:
    # Bound multipart spooling before reading a batch of permission letters.
    size = request.headers.get("content-length", "")
    if not size.isdecimal() or int(size) > DOCUMENT_LIMIT + 1024 * 1024:
        raise HTTPException(413)
    async with request.form(max_files=10, max_fields=200) as data:
        photo = await _draft(db, user, photo_id, lock=True)
        return await _save(request, db, user, storage, photo, data)


@router.post("/edit/autosave")
async def autosave(
    request: Request, photo_id: uuid.UUID, db: Database, user: Editor, storage: StorageDep
) -> Response:
    size = request.headers.get("content-length", "")
    if not size.isdecimal() or int(size) > 1024 * 1024:
        raise HTTPException(413)
    async with request.form(max_files=0, max_fields=200) as data:
        photo = await _draft(db, user, photo_id, lock=True)
        # Even a malformed background request cannot invoke document or move actions.
        if any(key in data for key in ("municipality_id", "remove_document", "documents")):
            raise HTTPException(400)
        return await _save(request, db, user, storage, photo, data, automatic=True)


async def _save(
    request: Request,
    db: Database,
    user: Editor,
    storage: StorageDep,
    photo: Photograph,
    data: FormData,
    *,
    automatic: bool = False,
) -> Response:
    _ = gettext(request)
    values = fields.initial_values(photo)
    revision = _revision(photo, values)
    for key, value in data.items():
        if isinstance(value, str):
            value = value.replace("\r\n", "\n").replace("\r", "\n")
            # Indentation and trailing spaces are significant in Markdown.
            values[key] = value if key == "text" and not value.isspace() else value.strip()
    if user.role != UserRole.ADMIN and values["municipality_id"] != str(photo.municipality_id):
        raise HTTPException(404)
    if "date_mode" in data:
        values["date_is_estimate"] = "1" if data.get("date_is_estimate") == "1" else ""
    # A background save needs at most one source, even for large collections.
    sources: dict[str, ArchivalSource] = {}
    if not automatic:
        sources = await _sources(db, photo)
    elif values["source"] == "new":
        if not values.get("source_key"):
            raise HTTPException(400)
        sources = await _sources(db, photo, only=_inline_id(user, photo, values))
    elif values["source"]:
        try:
            selected = uuid.UUID(values["source"])
        except ValueError:
            pass  # Report the invalid choice with the other field errors below.
        else:
            sources = await _sources(db, photo, only=selected)
    removed = {str(key) for key in data.getlist("remove_document")}
    if automatic and "verify" in data:
        if data.get("original_municipality_id") == str(photo.municipality_id) and (
            data.get("edit_revision") == revision
            or _matches_saved(user, photo, sources, values, data)
        ):
            return JSONResponse({"revision": revision}, headers=PRIVATE)
        return JSONResponse({}, status_code=409, headers=PRIVATE)
    if (
        data.get("original_municipality_id") != str(photo.municipality_id)
        or data.get("edit_revision") != revision
    ):
        if automatic:
            return JSONResponse({}, status_code=409, headers=PRIVATE)
        # Keep their input for copying, but never pair it with the latest revision.
        return _page(request, photo, sources, values, None, {}, removed, status_code=409)

    errors: dict[str, str] = {}
    for key in (
        *fields.PHOTO_FIELDS,
        *fields.PERMISSION_FIELDS,
        *("source_" + name for name in fields.SOURCE_FIELDS),
    ):
        if "\x00" in values.get(key, ""):
            errors[key] = N_("Remove invalid characters from this field.")
    start, end, precision = fields.parse_date(values, errors)
    fields.validate(values, errors)
    if values["source"] not in ("", "new") and values["source"] not in sources:
        errors["source"] = N_("Choose a source from this municipality or a shared source.")
    uploads = [f for f in data.getlist("documents") if isinstance(f, UploadFile) and f.filename]
    if any(not f.size or "\x00" in (f.filename or "") for f in uploads):
        errors["documents"] = N_("Choose a nonempty document with a valid filename.")
    if sum(f.size or 0 for f in uploads) > DOCUMENT_LIMIT:
        errors["documents"] = N_("Choose documents totaling at most 10 MiB.")
    town_id = photo.municipality_id
    pending = None if automatic else await db.get(PhotoMove, photo.id)
    if values["municipality_id"] != str(town_id):
        choices = {str(t.id): t.id for t in request.state.municipalities}
        if values["municipality_id"] not in choices:
            errors["municipality_id"] = N_("Choose a municipality.")
        elif pending:
            errors["municipality_id"] = N_("Wait for the previous move to finish.")
        else:
            town_id = choices[values["municipality_id"]]
    if errors:
        if automatic:
            return JSONResponse(
                {"errors": {k: _(v) for k, v in errors.items()}}, status_code=422, headers=PRIVATE
            )
        return _page(request, photo, sources, values, revision, errors, removed, status_code=422)

    town = await db.get_one(Municipality, photo.municipality_id)
    before = snapshot(photo)
    try:
        source_id = await _source(db, user, photo, values, sources, town_id)
    except _SharedSource as conflict:
        # The draft revision still matches. Let the editor choose the saved
        # source without losing pending metadata, uploads or removals.
        source = conflict.source
        if source.municipality_id not in (None, photo.municipality_id):
            raise HTTPException(404) from conflict
        message = N_(
            "Another photo uses this source. Select the saved source or choose a different one."
        )
        if automatic:
            return JSONResponse(
                {
                    "errors": {"source": _(message)},
                    "source": [str(source.id), _source_label(source)],
                },
                status_code=409,
                headers=PRIVATE,
            )
        return _page(
            request, photo, sources, values, revision, {"source": message}, removed, status_code=409
        )
    if town_id != town.id:
        photo.municipality_id = town_id
        db.add(PhotoMove(photograph_id=photo.id, source=town.storage_key))
        enqueue(move_photo, str(photo.id), session=db)
        if town.cover_photo_id == photo.id:
            previous = snapshot(town)
            town.cover_photo_id = None
            await record_activity(db, ActivityAction.UPDATED, town, actor=user, before=previous)
    for key in fields.PHOTO_FIELDS:
        setattr(photo, key, values[key] or None)
    photo.date_start, photo.date_end, photo.date_precision = start, end, precision
    photo.subject_status = SubjectStatus(values["subject_status"])
    photo.date_is_estimate = precision != DatePrecision.UNKNOWN and bool(values["date_is_estimate"])
    photo.rights_status = RightsStatus(values["rights_status"]) if values["rights_status"] else None
    photo.license = (
        CreativeCommons(values["license"])
        if photo.rights_status == RightsStatus.CREATIVE_COMMONS
        else None
    )
    photo.archival_source_id = source_id
    await record_activity(db, ActivityAction.UPDATED, photo, actor=user, before=before)
    added, deleted = await _permission(db, user, photo, values, uploads, removed)
    if automatic:
        # Capture normalized values and timestamps while we still hold the lock.
        await db.flush()
        revision = _revision(photo, fields.initial_values(photo))
        await db.commit()
        return JSONResponse({"revision": revision}, headers=PRIVATE)
    files = storage.namespace(town.storage_key)
    retired = retire(db, files, *deleted)
    if pending:
        # An interrupted move may have left a copy in both municipalities.
        retired.extend(retire(db, storage.namespace(pending.source), *deleted))
    added_keys = [files.key(doc.storage_key) for doc in added]
    try:
        for doc, upload in zip(added, uploads, strict=True):
            await files.put(doc.storage_key, await upload.read(), content_type=BINARY)
        flash(request, _("Draft saved."))
        await db.commit()
    except BaseException:
        with anyio.CancelScope(shield=True):
            await discard(storage, added_keys)
        raise
    path = f"/photos/{photo.id}/edit"
    await remove_retired(db, storage, retired)
    if request.headers.get("Accept") == "application/json":
        return JSONResponse({"location": path}, headers=PRIVATE)
    return RedirectResponse(path, status_code=303)
