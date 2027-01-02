"""Draft metadata, audit history and permission files across municipality boundaries."""

import re
import sys
import uuid
from contextlib import aclosing
from datetime import date
from inspect import unwrap
from unittest.mock import AsyncMock

import pytest
from dbsupport import add_municipality
from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from test_photo_upload import TOWN, client
from test_web_images import draft, queue

from app.images import jobs
from app.models.activity import ActivityAction, ActivityEntry
from app.models.photo import (
    ArchivalSource,
    ImageAsset,
    PermissionDocument,
    Photograph,
    PhotoMove,
    PhotoStatus,
    PrivateFileRemoval,
    UsePermission,
    derivatives_allowed,
)
from app.models.user import User, UserRole
from app.storage import get_storage

__all__ = ["client", "draft", "queue"]
pytestmark = pytest.mark.asyncio
type Draft = tuple[Photograph, ImageAsset]


async def edit_fields(client: AsyncClient, path: str) -> dict[str, str]:
    page = await client.get(path)
    assert page.status_code == 200
    fields = dict(
        re.findall(r'name="(original_municipality_id|edit_revision)" value="([^"]+)"', page.text)
    )
    assert len(fields) == 2
    return fields


async def save_draft(
    client: AsyncClient,
    path: str,
    data: dict[str, str],
    *,
    files: dict[str, tuple[str, bytes] | tuple[str, bytes, str]] | None = None,
) -> Response:
    return await client.post(path, data={**await edit_fields(client, path), **data}, files=files)


@pytest.mark.parametrize("automatic", [False, True])
async def test_subject_status_and_history(
    client: AsyncClient, draft: Draft, db_session: AsyncSession, automatic: bool
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    endpoint = path + "/autosave" if automatic else path
    previous = "unknown"
    for status in ("standing", "altered", "gone", "unknown"):
        data = {**await edit_fields(client, path), "subject_status": status}
        response = await client.post(endpoint, data=data)
        assert response.status_code == (200 if automatic else 303)
        page = await client.get(path)
        control = page.text.split('name="subject_status"')[1].split("</select>")[0]
        assert f'<option value="{status}" selected>' in control
        assert photo.subject_status == status
        entry = (
            await db_session.scalars(
                select(ActivityEntry).where(
                    ActivityEntry.entity_id == photo.id,
                    ActivityEntry.action == ActivityAction.UPDATED,
                    ActivityEntry.after["subject_status"].as_string() == status,
                )
            )
        ).one()
        assert entry.before == {"subject_status": previous}
        assert entry.after == {"subject_status": status}
        previous = status

    for invalid in ("", "maybe"):
        data = {**await edit_fields(client, path), "subject_status": invalid}
        response = await client.post(endpoint, data=data)
        assert response.status_code == 422
        assert "Choose one of the listed options." in response.text
        assert photo.subject_status == "unknown"


async def test_autosave_revisions_and_history(
    client: AsyncClient, draft: Draft, db_session: AsyncSession
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    endpoint = path + "/autosave"
    initial = await edit_fields(client, path)
    data = {
        **initial,
        "title": "Depot",
        "source": "new",
        "source_key": str(uuid.uuid4()),
        "source_name": "Museum",
        "basis": "permission_granted",
        "granted_by": "Private name",
        "notes": "Private grant",
    }
    saved = await client.post(endpoint, data=data)
    assert saved.status_code == 200 and saved.headers["cache-control"] == "private, no-store"
    assert "Private" not in saved.text
    assert saved.json() == {"revision": (await edit_fields(client, path))["edit_revision"]}
    source_id = photo.archival_source_id
    assert source_id and photo.title == "Depot"
    data.update(edit_revision=saved.json()["revision"], source_identifier="A1")
    updated = await client.post(endpoint, data=data)
    assert updated.status_code == 200
    assert updated.json() != saved.json()
    stale = await client.post(endpoint, data={**data, "title": "Stale"})
    assert stale.status_code == 409 and "revision" not in stale.json()
    data.update(edit_revision=updated.json()["revision"], notes="Private correction")
    result = await client.post(endpoint, data=data)
    assert result.status_code == 200 and result.json() != updated.json()
    data.update(edit_revision=result.json()["revision"], title="")
    invalid = await client.post(endpoint, data={**data, "date_mode": "year", "date_start": "1"})
    assert invalid.status_code == 422 and "date_start" in invalid.json()["errors"]
    assert photo.title == "Depot"
    cleared = await client.post(endpoint, data=data)
    assert cleared.status_code == 200 and photo.title is None
    data.update(edit_revision=cleared.json()["revision"])
    assert (await client.post(path, data=data)).status_code == 303
    source = (await db_session.scalars(select(ArchivalSource))).one()
    assert source.id == source_id == photo.archival_source_id and source.identifier == "A1"
    assert photo.use_permission.notes == "Private correction"
    entries = list(await db_session.scalars(select(ActivityEntry)))
    assert all(e.actor_id == photo.created_by for e in entries)
    assert "Private" not in str([(e.before, e.after) for e in entries])
    assert [e.after for e in entries if e.entity_id == source.id and e.before] == [
        {"identifier": "A1"}
    ]
    assert [
        e.after
        for e in entries
        if e.entity_id == photo.id
        and e.entity_type == "photograph"
        and e.before == {"title": "Depot"}
    ] == [{"title": None}]


async def test_cannot_rewrite_a_source_another_photo_has_adopted(
    client: AsyncClient, draft: Draft, db_session: AsyncSession
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    saved = await save_draft(client, path, {}, files={"documents": ("grant.txt", b"grant")})
    assert saved.status_code == 303
    doc = (await db_session.scalars(select(PermissionDocument))).one()
    files = get_storage().namespace("pontiac")
    original_size = await files.size()
    data = {
        **await edit_fields(client, path),
        "source": "new",
        "source_key": str(uuid.uuid4()),
        "source_name": "Library",
    }
    saved = await client.post(path + "/autosave", data=data)
    data.update(edit_revision=saved.json()["revision"])
    source = (await db_session.scalars(select(ArchivalSource))).one()
    other = Photograph(municipality_id=TOWN, archival_source_id=source.id)
    db_session.add(other)
    await db_session.commit()

    data.update(title="Station")
    edited = await client.post(path + "/autosave", data=data)
    assert edited.status_code == 200
    data.update(edit_revision=edited.json()["revision"], source_name="Other library", title="Depot")
    history = set(await db_session.scalars(select(ActivityEntry.id)))
    conflict = await client.post(path + "/autosave", data=data)
    assert conflict.status_code == 409
    assert conflict.json()["source"] == [str(source.id), "Library"]
    assert "revision" not in conflict.json()
    response = await client.post(
        path,
        data={**data, "remove_document": str(doc.id)},
        files={"documents": ("replacement.txt", b"replacement")},
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 409
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "private, no-store"
    assert 'href="#source"' in response.text and "Other library" in response.text
    assert f'name="edit_revision" value="{data["edit_revision"]}"' in response.text
    assert f'value="{doc.id}" checked' in response.text
    await db_session.refresh(source)
    assert (
        source.name == "Library"
        and photo.archival_source_id == other.archival_source_id == source.id
    )
    assert photo.title == "Station"
    assert (await db_session.scalars(select(PermissionDocument))).one() == doc
    assert await files.get(doc.storage_key) == b"grant"
    assert await files.size() == original_size
    assert set(await db_session.scalars(select(ActivityEntry.id))) == history


async def test_autosave_access_and_explicit_actions(
    client: AsyncClient, draft: Draft, db_session: AsyncSession
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    endpoint = path + "/autosave"
    other = await add_municipality(db_session, "dwight")
    evidence = {"documents": ("grant.txt", b"grant")}
    assert (await save_draft(client, path, {}, files=evidence)).status_code == 303
    doc = (await db_session.scalars(select(PermissionDocument))).one()
    data = {**await edit_fields(client, path), "title": "Depot"}
    for key, value in (("municipality_id", str(other.id)), ("remove_document", str(doc.id))):
        assert (await client.post(endpoint, data={**data, key: value})).status_code == 400
    assert (await client.post(endpoint, data=data, files=evidence)).status_code == 400
    assert photo.title is None and photo.municipality_id == TOWN
    assert (await db_session.scalars(select(PermissionDocument))).one().id == doc.id
    user = (await db_session.scalars(select(User))).one()
    user.role, user.municipality_id = UserRole.REPRESENTATIVE, other.id
    await db_session.commit()
    assert (await client.post(endpoint, data=data)).status_code == 404
    user.municipality_id = TOWN
    await db_session.commit()
    assert (await client.post(endpoint, data={**data, "status": "published"})).status_code == 200
    assert photo.title == "Depot" and photo.status == PhotoStatus.DRAFT
    photo.status = PhotoStatus.ARCHIVED
    await db_session.commit()
    assert (await client.post(endpoint, data=data)).status_code == 404


@pytest.mark.parametrize("intervening", ["search", "thumbnail", "redirect"])
async def test_draft_confirmation_survives_background_get(
    client: AsyncClient, draft: Draft, intervening: str
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    saved = await save_draft(client, path, {"title": "Station"})
    assert saved.status_code == 303

    if intervening == "search":
        response = await client.get("/places/search?q=Pont")
        assert response.status_code == 200 and "results" in response.json()
    elif intervening == "thumbnail":
        response = await client.get(f"/photos/{photo.id}/thumbnail")
        assert response.status_code == 200 and response.headers["content-type"] == "image/webp"
    else:
        assert (await client.get("/sign-in")).status_code == 303

    page = await client.get(saved.headers["location"])
    assert page.status_code == 200
    assert page.text.count("Draft saved.") == 1
    assert "Draft saved." not in (await client.get(path)).text


async def test_stale_save_after_move(
    client: AsyncClient, draft: Draft, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    other = await add_municipality(db_session, "dwight")
    queued = []
    monkeypatch.setattr(jobs.move_photo, "apply_async", lambda args, **kwargs: queued.extend(args))
    saved = await save_draft(client, path, {}, files={"documents": ("grant.txt", b"grant")})
    assert saved.status_code == 303
    doc = (await db_session.scalars(select(PermissionDocument))).one()
    stale = await edit_fields(client, path)
    stale.update(municipality_id=str(TOWN), alt_text="", title="Old tab", source="")
    moved = await save_draft(client, path, {"municipality_id": str(other.id)})
    assert moved.status_code == 303 and queued == [str(photo.id)]
    await unwrap(jobs.move_photo.run)(queued.pop())
    edited = await save_draft(client, path, {"alt_text": "A train arriving"})
    assert edited.status_code == 303
    history = set(await db_session.scalars(select(ActivityEntry.id)))
    response = await client.post(path, data=stale)
    assert response.status_code == 409
    assert "Old tab" in response.text and f'href="{path}"' in response.text
    assert 'name="edit_revision"' not in response.text
    assert response.headers["cache-control"] == "private, no-store"
    response = await client.post(
        path,
        data={**stale, "remove_document": str(doc.id)},
        files={"documents": ("replacement.txt", b"replacement")},
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 409
    await db_session.refresh(photo)
    assert photo.municipality_id == other.id and photo.alt_text == "A train arriving"
    assert photo.title is None and photo.archival_source_id is None
    assert not queued and await db_session.get(PhotoMove, photo.id) is None
    assert (await db_session.scalars(select(PermissionDocument))).one() == doc
    assert await get_storage().namespace("dwight").get(doc.storage_key) == b"grant"
    assert set(await db_session.scalars(select(ActivityEntry.id))) == history


async def test_stale_save_in_same_municipality(client: AsyncClient, draft: Draft) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    for changes, files in (
        ({"alt_text": "Station"}, None),
        ({"notes": "Private grant"}, None),
        ({}, {"documents": ("letter.txt", b"letter")}),
    ):
        stale = await edit_fields(client, path)
        assert (await save_draft(client, path, changes, files=files)).status_code == 303
        result = await client.post(
            path, data={**stale, "title": "Old", "notes": "", "alt_text": ""}
        )
        assert result.status_code == 409
    assert photo.title is None and photo.alt_text == "Station"
    assert photo.use_permission.notes == "Private grant"
    assert len(photo.use_permission.documents) == 1
    assert (await save_draft(client, path, {"title": "New"})).status_code == 303
    assert photo.title == "New"


async def test_requires_original_owner_and_revision(client: AsyncClient, draft: Draft) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    fields = await edit_fields(client, path)
    for name in fields:
        data = {**fields, "title": "Outdated"}
        del data[name]
        assert (await client.post(path, data=data)).status_code == 409
        data[name] = str(uuid.uuid4())
        assert (await client.post(path, data=data)).status_code == 409
    assert photo.title is None


async def test_dates(client: AsyncClient, draft: Draft, db_session: AsyncSession) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    for mode, first, last, precision, start, end in (
        ("day", "1901-05-20", "", "day", "1901-05-20", "1901-05-20"),
        ("month", "1904-02", "", "month", "1904-02-01", "1904-02-29"),
        ("year", "1905", "", "year", "1905-01-01", "1905-12-31"),
        ("decade", "1920s", "", "decade", "1920-01-01", "1929-12-31"),
        ("range", "1905", "1909", "year", "1905-01-01", "1909-12-31"),
        ("range", "1901-02", "1902-03", "month", "1901-02-01", "1902-03-31"),
        ("range", "1900s", "1920s", "decade", "1900-01-01", "1929-12-31"),
        ("range", "1901-02-03", "1901-02-04", "day", "1901-02-03", "1901-02-04"),
        ("unknown", "1920", "", "unknown", None, None),
    ):
        response = await save_draft(
            client,
            path,
            data={
                "date_mode": mode,
                "date_start": first,
                "date_end": last,
                "date_is_estimate": "1",
            },
        )
        assert response.status_code == 303
        await db_session.refresh(photo)
        assert photo.date_precision == precision
        assert photo.date_start == (date.fromisoformat(start) if start else None)
        assert photo.date_end == (date.fromisoformat(end) if end else None)
        assert photo.date_is_estimate == (mode != "unknown")
        page = await client.get(path)
        assert f'value="{mode}" selected' in page.text
        if last:
            assert f'value="{last}"' in page.text


async def test_metadata_and_log(
    client: AsyncClient, draft: Draft, db_session: AsyncSession
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    initial = await client.get(path)
    assert initial.headers["cache-control"] == "private, no-store"
    data = {
        "title": "Station",
        "text": "**Trains** arrive",
        "alt_text": "Two carriages",
        "historical_address": "Depot St",
        "current_address": "Main St",
        "photographer": "J. North",
        "source": "new",
        "source_name": "Town library",
        "source_identifier": "Q12",
        "source_url": "https://example.org:8443/catalog/12?collection=rail&year=1902#scan",
        "source_collection": "Rail",
        "rights_status": "creative_commons",
        "license": "CC-BY-4.0",
        "rights_holder": "City",
        "credit": "Museum",
        "rights_note": "By arrangement",
        "basis": "permission_granted",
        "granted_by": "Private grantor",
        "granted_on": "2024-05-12",
        "notes": "Private note",
        "scope": "display_and_derivatives",
    }
    assert (await save_draft(client, path, data)).status_code == 303
    assert photo.status == PhotoStatus.DRAFT and photo.credit == "Museum"
    assert photo.rights_uri == "https://creativecommons.org/licenses/by/4.0/"
    assert photo.photographer == "J. North" and photo.alt_text == "Two carriages"
    source = await db_session.get_one(ArchivalSource, photo.archival_source_id)
    assert source.municipality_id == TOWN and source.identifier == "Q12"
    assert source.url == data["source_url"]
    permission = await db_session.get_one(UsePermission, photo.id)
    assert permission.granted_on == date(2024, 5, 12)
    assert permission.recorded_by == photo.created_by and derivatives_allowed(photo)
    assert permission.notes == "Private note"
    data.update(source=str(source.id), title="Town station")
    for _ in range(2):
        assert (await save_draft(client, path, data)).status_code == 303
    entries = list(
        await db_session.scalars(select(ActivityEntry).order_by(ActivityEntry.created_at))
    )
    assert "Private" not in str([(e.before, e.after) for e in entries])
    edits = [e for e in entries if e.action == ActivityAction.UPDATED]
    assert len(edits) == 2
    assert edits[-1].before == {"title": "Station"}
    assert edits[-1].after == {"title": "Town station"}
    assert (await save_draft(client, path, {"rights_status": "unknown"})).status_code == 303
    assert photo.license is None


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
async def test_draft_preserves_markdown(
    client: AsyncClient, draft: Draft, db_session: AsyncSession, newline: str
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}"
    text = "    1901 Station Street\n    1902 Church Square  \n"
    live = await client.post(path + "/preview", data={"text": text})
    assert live.status_code == 200
    assert "<pre><code>1901 Station Street\n1902 Church Square  \n</code></pre>" in live.text

    data = {"title": "  Station  ", "text": text.replace("\n", newline)}
    assert (await save_draft(client, path + "/edit", data)).status_code == 303
    await db_session.refresh(photo)
    assert photo.text == text
    assert photo.title == "Station"
    saved = await client.get(path + "/preview")
    assert saved.status_code == 200
    assert live.text in saved.text

    assert (await save_draft(client, path + "/edit", {"text": " \r\n\t"})).status_code == 303
    assert photo.text is None


async def test_invalid_draft(client: AsyncClient, draft: Draft, db_session: AsyncSession) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    other = await add_municipality(db_session, "dwight")
    foreign = ArchivalSource(name="Secret collection", municipality_id=other.id)
    shared = ArchivalSource(name="Shared collection")
    db_session.add_all([foreign, shared])
    await db_session.commit()
    invalid = await save_draft(
        client,
        path,
        data={
            "title": "Unsaved",
            "date_mode": "range",
            "date_start": "1920",
            "date_end": "1900",
            "basis": "bogus",
            "source": str(foreign.id),
            "rights_status": "creative_commons",
            "granted_on": "2000-15-01",
        },
    )
    assert invalid.status_code == 422
    assert "Secret collection" not in invalid.text and "Shared collection" in invalid.text
    assert "Unsaved" in invalid.text and photo.title is None
    for key in ("source", "date-end", "license", "basis", "granted-on"):
        assert f'href="#{key}"' in invalid.text and f'id="{key}-error"' in invalid.text
    for start, end in [("1900-02-29", "1900-03-01"), ("1900", ""), ("1900", "1901-02")]:
        response = await save_draft(
            client,
            path,
            data={
                "date_mode": "range",
                "date_start": start,
                "date_end": end,
                "source": "new",
                "source_url": "javascript:alert(1)",
            },
        )
        assert response.status_code == 422 and "source-name-error" in response.text
        assert "source-url-error" in response.text
    assert (await save_draft(client, path, {"source": str(shared.id)})).status_code == 303
    assert photo.archival_source_id == shared.id


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org:archive/1902",
        "https://example.org:65536/1902",
        "https://town library.example.org/1902",
    ],
)
async def test_invalid_source_url(
    client: AsyncClient, draft: Draft, db_session: AsyncSession, url: str
) -> None:
    photo, _ = draft
    response = await save_draft(
        client,
        f"/photos/{photo.id}/edit",
        data={"source": "new", "source_name": "Town library", "source_url": url},
    )
    assert response.status_code == 422
    assert 'href="#source-url"' in response.text and 'id="source-url-error"' in response.text
    assert f'value="{url}"' in response.text
    await db_session.refresh(photo)
    assert photo.archival_source_id is None
    assert await db_session.scalar(select(ArchivalSource.id)) is None


async def test_documents(client: AsyncClient, draft: Draft, db_session: AsyncSession) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}"
    evidence = {"documents": ("../web/private letter.pdf", b"evidence", "text/html")}
    saved = await save_draft(client, path + "/edit", {}, files=evidence)
    assert saved.status_code == 303
    assert photo.use_permission.basis is None and not derivatives_allowed(photo)
    doc = (await db_session.scalars(select(PermissionDocument))).one()
    files = get_storage().namespace("pontiac")
    assert await files.get(doc.storage_key) == b"evidence"
    assert doc.filename == "private letter.pdf"
    assert not (await files.size()).public
    url = path + "/documents/" + str(doc.id)
    result = await client.get(url)
    assert result.content == b"evidence"
    assert result.headers["cache-control"] == "private, no-store"
    assert result.headers["content-disposition"].endswith("private%20letter.pdf")
    assert result.headers["content-type"] == "application/octet-stream"
    assert (await client.get("https://theold.town" + url)).status_code == 404
    assert (await client.get(f"/photos/{uuid.uuid4()}/documents/{doc.id}")).status_code == 404
    other = await add_municipality(db_session, "dwight")
    user = (await db_session.scalars(select(User))).one()
    user.role, user.municipality_id = UserRole.REPRESENTATIVE, other.id
    await db_session.commit()
    for suffix in (url, path + "/edit"):
        assert (await client.get(suffix)).status_code == 404
    assert (await client.post(path + "/edit", files=evidence)).status_code == 404
    assert (await client.post(path + "/preview", data={"text": "x"})).status_code == 404
    user.municipality_id = TOWN
    await db_session.commit()
    assert (await client.get(url)).content == b"evidence"
    assert "Photo municipality" not in (await client.get(path + "/edit")).text
    move = await save_draft(client, path + "/edit", {"municipality_id": str(other.id)})
    assert move.status_code == 404
    removed = await save_draft(client, path + "/edit", {"remove_document": str(doc.id)})
    assert removed.status_code == 303
    assert not await files.exists(doc.storage_key)
    assert (await client.get(url)).status_code == 404
    assert "letter.pdf" not in str(
        (await db_session.execute(select(ActivityEntry.before, ActivityEntry.after))).all()
    )
    client.cookies.clear()
    assert (await client.get(url)).is_redirect


async def test_remove_document_during_download(
    client: AsyncClient, draft: Draft, db_session: AsyncSession
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    await save_draft(client, path, {}, files={"documents": ("letter.txt", b"letter")})
    doc = (await db_session.scalars(select(PermissionDocument))).one()
    files = get_storage().namespace("pontiac")
    async with aclosing(files.stream(doc.storage_key)) as download:
        assert await anext(download) == b"letter"
        removed = await save_draft(client, path, {"remove_document": str(doc.id)})
        assert removed.status_code == 303
        assert await db_session.scalar(select(PermissionDocument)) is None
        # Windows denies unlink while the download is open. Linux allows it.
        if sys.platform == "win32":
            assert await files.exists(doc.storage_key)
            assert await db_session.get(PrivateFileRemoval, files.key(doc.storage_key))
    await unwrap(jobs.reconcile_web_images.run)()
    assert not await files.exists(doc.storage_key)
    assert await db_session.scalar(select(PrivateFileRemoval)) is None


async def test_retry_document_removal_after_move(
    client: AsyncClient, draft: Draft, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo, asset = draft
    path = f"/photos/{photo.id}/edit"
    other = await add_municipality(db_session, "dwight")
    monkeypatch.setattr(jobs.move_photo, "apply_async", lambda *args, **kwargs: None)
    await save_draft(
        client, path, {"municipality_id": str(other.id)}, files={"documents": ("grant", b"grant")}
    )
    doc = (await db_session.scalars(select(PermissionDocument))).one()
    storage = get_storage()
    old, new = storage.namespace("pontiac"), storage.namespace("dwight")
    # The move copied the document but stopped before deleting the source.
    await new.put(doc.storage_key, b"grant", content_type="application/octet-stream")
    with monkeypatch.context() as patch:
        patch.setattr(storage, "delete", AsyncMock(side_effect=OSError("offline")))
        removed = await save_draft(client, path, {"remove_document": str(doc.id)})
        assert removed.status_code == 303
    assert set(await db_session.scalars(select(PrivateFileRemoval.key))) == {
        old.key(doc.storage_key),
        new.key(doc.storage_key),
    }
    await unwrap(jobs.move_photo.run)(str(photo.id))
    await old.delete(doc.storage_key)  # Already missing by the time the retry runs.
    await unwrap(jobs.reconcile_web_images.run)()
    assert await db_session.scalar(select(PrivateFileRemoval)) is None
    assert not await new.exists(doc.storage_key)
    assert await new.exists(asset.storage_key)


async def test_document_removal_rolls_back_with_edit(
    client: AsyncClient, draft: Draft, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    await save_draft(client, path, {}, files={"documents": ("letter", b"letter")})
    doc = (await db_session.scalars(select(PermissionDocument))).one()
    key = get_storage().namespace("pontiac").key(doc.storage_key)
    data = {**await edit_fields(client, path), "remove_document": str(doc.id)}

    with monkeypatch.context() as patch:
        patch.setattr(db_session, "commit", AsyncMock(side_effect=RuntimeError("commit failed")))
        assert (await client.post(path, data=data)).status_code == 500
    await db_session.flush()
    assert await db_session.get(PrivateFileRemoval, key)
    assert await db_session.scalar(select(PermissionDocument)) is None
    await db_session.rollback()
    await unwrap(jobs.reconcile_web_images.run)()
    assert await db_session.scalar(select(PrivateFileRemoval)) is None
    assert await db_session.scalar(select(PermissionDocument)) is not None
    assert await get_storage().get(key) == b"letter"


async def test_interrupted_cleanup_after_commit(
    client: AsyncClient, draft: Draft, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    await save_draft(client, path, {}, files={"documents": ("letter", b"letter")})
    doc = (await db_session.scalars(select(PermissionDocument))).one()
    key = get_storage().namespace("pontiac").key(doc.storage_key)
    data = {**await edit_fields(client, path), "remove_document": str(doc.id)}
    commit = db_session.commit

    async def interrupt_cleanup() -> None:
        await commit()
        monkeypatch.setattr(db_session, "commit", AsyncMock(side_effect=SQLAlchemyError()))

    monkeypatch.setattr(db_session, "commit", interrupt_cleanup)
    assert (await client.post(path, data=data)).status_code == 303
    assert not await get_storage().exists(key)
    assert await db_session.get(PrivateFileRemoval, key)
    monkeypatch.setattr(db_session, "commit", commit)
    await unwrap(jobs.reconcile_web_images.run)()
    assert await db_session.scalar(select(PrivateFileRemoval)) is None


async def test_move_and_retry(
    client: AsyncClient, draft: Draft, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo, asset = draft
    path = f"/photos/{photo.id}"
    other = await add_municipality(db_session, "dwight")
    queued = []
    monkeypatch.setattr(jobs.move_photo, "apply_async", lambda args, **kwargs: queued.extend(args))
    await save_draft(client, path + "/edit", {"source": "new", "source_name": "Museum"})
    original_source = photo.archival_source_id
    saved = await save_draft(
        client,
        path + "/edit",
        data={"municipality_id": str(other.id)},
        files={"documents": ("letter.txt", b"letter")},
    )
    assert saved.status_code == 303 and queued == [str(photo.id)]
    assert photo.municipality_id == other.id and photo.archival_source_id != original_source
    assert (await db_session.get_one(ArchivalSource, original_source)).municipality_id == TOWN
    assert (
        await db_session.get_one(ArchivalSource, photo.archival_source_id)
    ).municipality_id == other.id
    assert (await client.get(path + "/original")).status_code == 200
    assert (
        await save_draft(client, path + "/edit", {"municipality_id": str(TOWN)})
    ).status_code == 422
    doc = (await db_session.scalars(select(PermissionDocument))).one()
    url = path + "/documents/" + str(doc.id)
    assert (await client.get(url)).content == b"letter"
    queued.clear()
    await unwrap(jobs.reconcile_web_images.run)()
    assert queued == [str(photo.id)]
    storage = get_storage()
    old, new = storage.namespace("pontiac"), storage.namespace("dwight")
    paths = [asset.storage_key, asset.thumbnail_key, doc.storage_key]
    expected = {key: await old.get(key) for key in paths}
    run = unwrap(jobs.move_photo.run)
    with monkeypatch.context() as patch:
        patch.setattr(storage, "put", AsyncMock(side_effect=OSError("offline")))
        with pytest.raises(OSError, match="offline"):
            await run(queued[0])
    assert await db_session.get(PhotoMove, photo.id)
    assert (await client.get(url)).content == b"letter"
    await run(queued[0])
    await run(queued[0])
    for key in paths:
        assert not await old.exists(key)
        assert await new.get(key) == expected[key]
    assert (await client.get(url)).content == b"letter"
    assert not await db_session.get(PhotoMove, photo.id)
