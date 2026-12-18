"""Draft metadata, audit history and permission files across municipality boundaries."""

import uuid
from datetime import date
from inspect import unwrap
from unittest.mock import AsyncMock

import pytest
from dbsupport import add_municipality
from httpx import AsyncClient
from sqlalchemy import select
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
    UsePermission,
    derivatives_allowed,
)
from app.models.user import User, UserRole
from app.storage import get_storage

__all__ = ["client", "draft", "queue"]
pytestmark = pytest.mark.asyncio
type Draft = tuple[Photograph, ImageAsset]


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
        response = await client.post(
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
    assert (await client.post(path, data=data)).status_code == 303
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
        assert (await client.post(path, data=data)).status_code == 303
    entries = list(
        await db_session.scalars(select(ActivityEntry).order_by(ActivityEntry.created_at))
    )
    assert "Private" not in str([(e.before, e.after) for e in entries])
    edits = [e for e in entries if e.action == ActivityAction.UPDATED]
    assert len(edits) == 2
    assert edits[-1].before == {"title": "Station"}
    assert edits[-1].after == {"title": "Town station"}
    assert (await client.post(path, data={"rights_status": "unknown"})).status_code == 303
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
    assert (await client.post(path + "/edit", data=data)).status_code == 303
    await db_session.refresh(photo)
    assert photo.text == text
    assert photo.title == "Station"
    saved = await client.get(path + "/preview")
    assert saved.status_code == 200
    assert live.text in saved.text

    assert (await client.post(path + "/edit", data={"text": " \r\n\t"})).status_code == 303
    assert photo.text is None


async def test_invalid_draft(client: AsyncClient, draft: Draft, db_session: AsyncSession) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/edit"
    other = await add_municipality(db_session, "dwight")
    foreign = ArchivalSource(name="Secret collection", municipality_id=other.id)
    shared = ArchivalSource(name="Shared collection")
    db_session.add_all([foreign, shared])
    await db_session.commit()
    invalid = await client.post(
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
        response = await client.post(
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
    assert (await client.post(path, data={"source": str(shared.id)})).status_code == 303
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
    response = await client.post(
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
    saved = await client.post(path + "/edit", files=evidence)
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
    move = await client.post(path + "/edit", data={"municipality_id": str(other.id)})
    assert move.status_code == 404
    removed = await client.post(path + "/edit", data={"remove_document": str(doc.id)})
    assert removed.status_code == 303
    assert not await files.exists(doc.storage_key)
    assert (await client.get(url)).status_code == 404
    assert "letter.pdf" not in str(
        (await db_session.execute(select(ActivityEntry.before, ActivityEntry.after))).all()
    )
    client.cookies.clear()
    assert (await client.get(url)).is_redirect


async def test_move_and_retry(
    client: AsyncClient, draft: Draft, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo, asset = draft
    path = f"/photos/{photo.id}"
    other = await add_municipality(db_session, "dwight")
    queued = []
    monkeypatch.setattr(jobs.move_photo, "apply_async", lambda args, **kwargs: queued.extend(args))
    await client.post(path + "/edit", data={"source": "new", "source_name": "Museum"})
    original_source = photo.archival_source_id
    saved = await client.post(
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
        await client.post(path + "/edit", data={"municipality_id": str(TOWN)})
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
