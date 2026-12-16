"""Exercise status changes with a real database, local storage and job bodies."""

import hashlib
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from inspect import unwrap
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
import pyvips
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_photo_upload import CONFIRMED, client

from app.db import utc_now
from app.images import jobs
from app.jobs import broker
from app.models.photo import (
    DerivativeStatus,
    ImageAsset,
    ImageKind,
    Photograph,
    PhotoStatus,
    WebFileSet,
)
from app.storage import IMMUTABLE, NotFoundError, get_storage
from app.templating import templates

__all__ = ["client"]
pytestmark = pytest.mark.asyncio


@pytest.fixture
def queue(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    @asynccontextmanager
    async def session() -> AsyncIterator[AsyncSession]:
        yield db_session

    queued: list[str] = []
    monkeypatch.setattr(jobs, "job_session", session)
    monkeypatch.setattr(broker, "claim", lambda *args: True)
    monkeypatch.setattr(
        jobs.update_web_images, "apply_async", lambda args, **kwargs: queued.extend(args)
    )
    return queued


async def run_jobs(queue: list[str]) -> None:
    while queue:
        await unwrap(jobs.update_web_images.run)(queue.pop(0))


@pytest_asyncio.fixture
async def draft(
    client: AsyncClient, db_session: AsyncSession, queue: list[str]
) -> tuple[Photograph, ImageAsset]:
    scan = pyvips.Image.black(800, 400, bands=3).jpegsave_buffer()
    response = await client.post("/photos", headers=CONFIRMED, content=scan)
    assert response.status_code == 303 and not queue
    return (
        (await db_session.scalars(select(Photograph))).one(),
        (await db_session.scalars(select(ImageAsset))).one(),
    )


async def publish(db: AsyncSession, photo: Photograph, queue: list[str]) -> None:
    photo.published_at = utc_now()
    photo.status = PhotoStatus.PUBLISHED
    await db.flush()
    assert not queue
    await db.commit()
    assert queue
    await run_jobs(queue)


@pytest.mark.parametrize(
    "hidden", [PhotoStatus.UNPUBLISHED, PhotoStatus.ARCHIVED, PhotoStatus.HIDDEN_BY_CLAIM]
)
async def test_publication(
    client: AsyncClient,
    draft: tuple[Photograph, ImageAsset],
    db_session: AsyncSession,
    queue: list[str],
    hidden: PhotoStatus,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo, asset = draft
    files = get_storage().namespace("pontiac")
    purge = AsyncMock()
    monkeypatch.setattr(files.storage, "purge", purge)
    assert (await files.size()).public == 0 and not asset.derivative_keys
    await publish(db_session, photo, queue)
    assert asset.derivative_status == DerivativeStatus.READY
    assert asset.web_widths == [320, 640, 800]
    keys = asset.derivative_keys
    assert len(keys) == 5
    for label, path in keys.items():
        data = await files.get(path)
        assert path.startswith(f"web/{asset.id}/{label}-")
        assert hashlib.sha256(data).hexdigest()[:24] in path
        response = await client.get("https://theold.town" + files.public_url(path))
        assert response.content == data
        assert response.headers["cache-control"] == IMMUTABLE
        assert response.headers["content-type"] == ("image/jpeg" if label == "og" else "image/webp")
    picture = templates.env.get_template("components/picture.html").module.picture
    markup = picture(photo, asset, files, 'A "bridge"')
    assert "A &#34;bridge&#34;" in markup and 'loading="lazy"' in markup
    assert ", ".join(f"{files.public_url(keys[str(w)])} {w}w" for w in asset.web_widths) in markup
    assert "originals/" not in markup and ".jpg" not in markup
    photo.status = hidden
    await db_session.commit()
    assert not picture(photo, asset, files, "Bridge").strip()
    await run_jobs(queue)
    assert asset.derivative_status == DerivativeStatus.ABSENT
    assert not asset.derivative_keys and (await files.size()).public == 0
    purge.assert_awaited_once_with(sorted(files.public_url(k) for k in keys.values()))
    assert await files.exists(asset.storage_key) and await files.exists(asset.thumbnail_key)
    await publish(db_session, photo, queue)
    assert asset.derivative_keys == keys
    assert all([await files.exists(path) for path in keys.values()])


async def test_versions_and_admin_regeneration(
    client: AsyncClient,
    draft: tuple[Photograph, ImageAsset],
    db_session: AsyncSession,
    queue: list[str],
) -> None:
    photo, original = draft
    path = f"/photos/{photo.id}"
    action = path + "/regenerate"
    assert (await client.post(action)).status_code == 404
    assert action not in (await client.get(path)).text
    files = get_storage().namespace("pontiac")
    data = pyvips.Image.black(120, 100).webpsave_buffer()
    version = ImageAsset(
        photograph_id=photo.id,
        kind=ImageKind.COLORIZED,
        is_ai_generated=False,
        checked_against_original_by=photo.created_by,
        checked_against_original_at=utc_now(),
        storage_key=f"originals/{photo.id}/{uuid.uuid4()}.webp",
        checksum=hashlib.sha256(data).hexdigest(),
        received_width=120,
        received_height=100,
        stored_width=120,
        stored_height=100,
        mime_type="image/webp",
        file_size=len(data),
    )
    await files.put(version.storage_key, data, content_type="image/webp")
    db_session.add(version)
    await db_session.commit()
    assert (await client.get(f"{path}/original?version={version.id}")).content == data
    assert (await client.get(f"{path}/original?version={uuid.uuid4()}")).status_code == 404
    await publish(db_session, photo, queue)
    assert original.web_widths and version.web_widths == [120]
    assert action in (await client.get(path)).text
    missing = original.derivative_keys["thumb"]
    await files.delete(missing)
    assert (await client.post(action)).status_code == 303
    assert set(queue) == {str(original.id), str(version.id)}
    await run_jobs(queue)
    assert await files.exists(missing)

    old_paths = set(version.derivative_keys.values())
    version.storage_key = f"originals/{photo.id}/{uuid.uuid4()}.webp"
    await files.put(
        version.storage_key,
        pyvips.Image.black(200, 200).webpsave_buffer(),
        content_type="image/webp",
    )
    await db_session.commit()
    await run_jobs(queue)
    assert version.web_widths == [200]
    for old in old_paths.difference(version.derivative_keys.values()):
        assert not await files.exists(old)
    await db_session.delete(version)
    await db_session.commit()
    await run_jobs(queue)
    for key in version.derivative_keys.values():
        assert not await files.exists(key)
    for key in original.derivative_keys.values():
        assert await files.exists(key)


async def test_failed_generation_and_purge_are_retryable(
    draft: tuple[Photograph, ImageAsset],
    db_session: AsyncSession,
    queue: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo, asset = draft
    key = str(asset.id)
    photo.published_at = utc_now()
    photo.status = PhotoStatus.PUBLISHED
    await db_session.commit()
    files = get_storage().namespace("pontiac")
    with monkeypatch.context() as patch:
        patch.setattr(files.storage, "put", AsyncMock(side_effect=OSError("full")))
        with pytest.raises(OSError, match="full"):
            await run_jobs(queue)
    await db_session.refresh(asset)
    assert asset.derivative_status == DerivativeStatus.FAILED
    assert not asset.derivative_keys
    assert jobs.update_web_images.max_retries > 0
    await run_jobs([key])
    assert asset.derivative_status == DerivativeStatus.READY
    await db_session.refresh(photo)
    photo.status = PhotoStatus.UNPUBLISHED
    await db_session.commit()
    purge = AsyncMock(side_effect=[OSError("offline"), None])
    monkeypatch.setattr(files.storage, "purge", purge)
    with pytest.raises(OSError, match="offline"):
        await run_jobs(queue)
    assert (await files.size()).public == 0
    assert await db_session.get(WebFileSet, asset.id)
    await unwrap(jobs.reconcile_web_images.run)()
    assert queue == [key]
    await run_jobs(queue)
    assert purge.await_count == 2 and await db_session.get(WebFileSet, asset.id) is None


async def test_replacement_failure_still_retires_every_previous_copy(
    draft: tuple[Photograph, ImageAsset],
    db_session: AsyncSession,
    queue: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo, asset = draft
    await publish(db_session, photo, queue)
    previous = asset.derivative_keys
    files = get_storage().namespace("pontiac")
    purge = AsyncMock()
    monkeypatch.setattr(files.storage, "purge", purge)
    asset.storage_key = f"originals/{photo.id}/missing.webp"
    await db_session.commit()
    with pytest.raises(NotFoundError):
        await run_jobs(queue)
    await db_session.refresh(asset)
    assert asset.derivative_status == DerivativeStatus.FAILED
    assert not asset.derivative_keys and (await files.size()).public == 0
    purge.assert_awaited_once_with(sorted(files.public_url(k) for k in previous.values()))


async def test_rollback_keeps_published_images(
    draft: tuple[Photograph, ImageAsset],
    db_session: AsyncSession,
    queue: list[str],
) -> None:
    photo, asset = draft
    await publish(db_session, photo, queue)
    photo.status = PhotoStatus.UNPUBLISHED
    await db_session.flush()
    await db_session.rollback()
    await db_session.refresh(asset)
    await db_session.commit()
    assert not queue
    assert asset.derivative_status == DerivativeStatus.READY
    assert (await get_storage().namespace("pontiac").size()).public > 0


async def test_lost_enqueue_and_hide_during_generation(
    draft: tuple[Photograph, ImageAsset],
    db_session: AsyncSession,
    queue: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    photo, asset = draft
    photo.published_at = utc_now()
    photo.status = PhotoStatus.PUBLISHED
    await db_session.commit()
    queue.clear()
    await unwrap(jobs.reconcile_web_images.run)()
    assert queue == [str(asset.id)]
    storage = get_storage()
    read = storage.get

    async def hide(key: str) -> bytes:
        photo.status = PhotoStatus.HIDDEN_BY_CLAIM
        await db_session.commit()
        return await read(key)

    monkeypatch.setattr(storage, "get", hide)
    await run_jobs(queue)
    assert asset.derivative_status == DerivativeStatus.ABSENT
    assert (await storage.namespace("pontiac").size()).public == 0


async def test_admin_media_requires_sign_in(
    client: AsyncClient, draft: tuple[Photograph, ImageAsset]
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}"
    assert path + "/thumbnail" in (await client.get("/photos")).text
    assert path + "/original" in (await client.get(path)).text
    client.cookies.clear()
    for suffix in ("/thumbnail", "/original"):
        response = await client.get(path + suffix)
        assert response.is_redirect and "/sign-in" in response.headers["location"]
