"""Version uploads, review and publication through the admin endpoints."""

import hashlib
from datetime import date
from inspect import unwrap
from unittest.mock import AsyncMock
from urllib.parse import urlencode

import pytest
import pyvips
from dbsupport import add_municipality
from httpx import AsyncClient, Response
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession
from test_photo_edit import save_draft
from test_photo_publication import Draft, ready, version
from test_photo_upload import CONFIRMED, TOWN, client
from test_web_images import draft, queue, run_jobs

from app.config import get_settings
from app.db import utc_now
from app.images.jobs import reconcile_web_images
from app.models.activity import ActivityAction, ActivityEntry
from app.models.photo import (
    DerivativeStatus,
    ImageAsset,
    ImageKind,
    PermissionScope,
    Photograph,
    PhotoMove,
)
from app.models.user import User, UserRole
from app.rights import CreativeCommons, RightsStatus
from app.storage import NotFoundError, get_storage

__all__ = ["client", "draft", "queue", "ready"]
pytestmark = pytest.mark.asyncio
PROJECT = {"label": "ai", "credit": "Color tool", "made_by_project": "1"}
TODAY = {"capture_date": "2026-01-05", "credit": "Artist & co.", "rights_status": "unknown"}


def scan(width: int = 320) -> bytes:
    return pyvips.Image.black(width, 200).pngsave_buffer()


async def upload(
    client: AsyncClient,
    photo: Photograph,
    kind: str,
    fields: dict[str, str],
    *,
    old: ImageAsset | None = None,
    width: int = 320,
) -> Response:
    path = f"/photos?photo_id={photo.id}&kind={kind}"
    if old:
        path += f"&replace={old.id}"
    return await client.post(
        path, content=scan(width), headers={**CONFIRMED, "X-Version-Details": urlencode(fields)}
    )


async def get_version(db: AsyncSession, kind: str) -> ImageAsset:
    return (await db.scalars(select(ImageAsset).where(ImageAsset.kind == kind))).one()


@pytest.mark.parametrize("thumbnail", [True, False])
@pytest.mark.parametrize("use_version", [False, True])
async def test_private_image_query(
    client: AsyncClient, draft: Draft, db_session: AsyncSession, thumbnail: bool, use_version: bool
) -> None:
    photo, asset = draft
    path = f"/photos/{photo.id}/" + ("thumbnail" if thumbnail else "original")
    if use_version:
        assert (await upload(client, photo, "present_day", TODAY)).status_code == 303
        asset = await get_version(db_session, "present_day")
        path += f"?version={asset.id}"
    key = asset.thumbnail_key if thumbnail else asset.storage_key
    expected = await get_storage().namespace("pontiac").get(key)
    db_session.expunge_all()
    connection = (await db_session.connection()).sync_connection
    queries: list[str] = []

    @event.listens_for(connection, "before_cursor_execute")
    def capture(_conn, _cursor, statement, _parameters, _context, _many):
        sql = statement.lower()
        if any(table in sql for table in ("municipality.", "photograph.", "image_asset.")):
            queries.append(sql)

    try:
        response = await client.get(path)
    finally:
        event.remove(connection, "before_cursor_execute", capture)

    assert response.status_code == 200 and response.content == expected
    # One scoped lookup, without the switcher, map shapes, photo text or web copies.
    assert len(queries) == 1
    sql = queries[0]
    assert "municipality.storage_key" in sql and "image_asset.id" in sql
    assert "municipality.name" not in sql
    assert "municipality.boundary" not in sql and "municipality.tile_areas" not in sql
    assert "photograph.text" not in sql and "image_asset.derivative_keys" not in sql
    assert ("image_asset.storage_key" in sql) == (not thumbnail)


async def test_version_thumbnail_during_move(
    client: AsyncClient, draft: Draft, db_session: AsyncSession
) -> None:
    photo, original = draft
    assert (await upload(client, photo, "present_day", TODAY)).status_code == 303
    asset = await get_version(db_session, "present_day")
    path = f"/photos/{photo.id}/thumbnail?version={asset.id}"
    destination = await add_municipality(db_session, "dwight")
    photo.municipality_id = destination.id
    db_session.add(PhotoMove(photograph_id=photo.id, source="pontiac"))
    user = (await db_session.scalars(select(User))).one()
    user.role = UserRole.REPRESENTATIVE
    user.municipality_id = TOWN
    await db_session.commit()

    # The file is still in Pontiac, but only Dwight's representative may read it.
    assert (await client.get(path)).status_code == 404
    user.municipality_id = destination.id
    await db_session.commit()
    expected = await get_storage().namespace("pontiac").get(asset.thumbnail_key)
    assert (await client.get(path)).content == expected

    await db_session.delete(original)
    await db_session.commit()
    assert (await client.get(path)).status_code == 404


async def test_add_check_publish(
    client: AsyncClient, ready: Draft, db_session: AsyncSession, queue: list[str]
) -> None:
    photo, original = ready
    path = f"/photos/{photo.id}"
    external = {"credit": "Artist", "rights_status": "public_domain"}
    assert (await upload(client, photo, "colorized", external)).status_code == 422
    assert (
        await upload(client, photo, "colorized", dict(external, label="manual"))
    ).status_code == 303
    asset = await get_version(db_session, "colorized")
    assert asset.is_ai_generated is False and asset.credit == "Artist"
    assert not asset.made_by_project and asset.rights_status == RightsStatus.PUBLIC_DOMAIN
    assert asset.license is None and asset.checked_against_original_by is None
    assert (await client.post(path + "/publish")).status_code == 422
    review = f"{path}/versions/{asset.id}/review"
    page = await client.get(review)
    for image in (original, asset):
        assert f"/original?version={image.id}" in page.text
    start = utc_now()
    assert (await client.post(review, data={"original_id": str(original.id)})).status_code == 303
    assert start <= asset.checked_against_original_at <= utc_now()
    assert asset.checked_against_original_by == photo.created_by
    detail = await client.get(path)
    assert f"/thumbnail?version={asset.id}" in detail.text and "by Editor" in detail.text
    assert "Preparing web copies" not in detail.text
    assert (await client.post(path + "/publish")).status_code == 303
    assert set(queue) == {str(asset.id), str(original.id)}
    entries = (
        await db_session.scalars(
            select(ActivityEntry)
            .where(ActivityEntry.entity_id == asset.id)
            .order_by(ActivityEntry.created_at)
        )
    ).all()
    assert [e.action for e in entries] == [ActivityAction.UPLOADED, ActivityAction.UPDATED]
    assert all(e.actor_id == photo.created_by and e.municipality_id == TOWN for e in entries)


async def test_no_label_or_anonymous_review(
    client: AsyncClient, ready: Draft, db_session: AsyncSession
) -> None:
    photo, original = ready
    asset = await version(db_session, ready, ImageKind.COLORIZED)
    await db_session.commit()
    review = f"/photos/{photo.id}/versions/{asset.id}/review"
    data = {"original_id": str(original.id)}
    assert (await client.post(review, data=data)).status_code == 422
    asset.is_ai_generated = False
    user = (await db_session.scalars(select(User))).one()
    user.display_name = "  "
    await db_session.commit()
    assert (await client.post(review, data=data)).status_code == 422
    assert asset.checked_against_original_by is asset.checked_against_original_at is None


@pytest.mark.parametrize("kind", ["colorized", "restored"])
async def test_derivative_permissions(
    client: AsyncClient, ready: Draft, db_session: AsyncSession, kind: str
) -> None:
    photo, _ = ready
    files = get_storage().namespace("pontiac")
    initial = await files.size()
    photo.use_permission.scope = PermissionScope.DISPLAY_ONLY
    await db_session.commit()
    result = await upload(client, photo, kind, PROJECT)
    assert result.status_code == 422 and "does not allow altered versions" in result.text
    assert "Add colorization" not in (await client.get(f"/photos/{photo.id}")).text
    photo.use_permission.scope = None
    photo.rights_status = RightsStatus.CREATIVE_COMMONS
    for license in (CreativeCommons.BY_ND, CreativeCommons.BY_ND_2_0):
        photo.license = license
        await db_session.commit()
        assert (await upload(client, photo, kind, PROJECT)).status_code == 422
    assert initial == await files.size()
    assert (await upload(client, photo, "present_day", TODAY)).status_code == 303


async def test_earlier_version_license(
    client: AsyncClient, ready: Draft, db_session: AsyncSession
) -> None:
    photo, _ = ready
    path = f"/photos/{photo.id}"
    page = await client.get(path + "/versions/new?kind=present_day")
    assert '<option value="CC-BY-NC-ND-1.0">CC BY-NC-ND 1.0</option>' in page.text
    fields = dict(TODAY, rights_status="creative_commons", license="CC-BY-NC-ND-1.0")
    assert (await upload(client, photo, "present_day", fields)).status_code == 303
    asset = await get_version(db_session, "present_day")
    assert asset.license is CreativeCommons.BY_NC_ND_1_0
    assert "CC BY-NC-ND 1.0" in (await client.get(path)).text


async def test_sharealike_upload(
    client: AsyncClient, ready: Draft, db_session: AsyncSession
) -> None:
    photo, _ = ready
    photo.rights_status = RightsStatus.CREATIVE_COMMONS
    photo.license = CreativeCommons.BY_SA_2_0
    await db_session.commit()
    assert (await upload(client, photo, "colorized", PROJECT)).status_code == 303
    color = await get_version(db_session, "colorized")
    assert color.license == CreativeCommons.BY_SA_2_0
    invalid = dict(PROJECT, license="CC0")
    for old in (None, color):
        response = await upload(client, photo, "colorized", invalid, old=old)
        assert response.status_code == 422 and "Choose a license compatible" in response.text
        assert await get_version(db_session, "colorized") == color
    external = dict(invalid, made_by_project="0", rights_status="creative_commons")
    assert (await upload(client, photo, "restored", external)).status_code == 303
    assert (await get_version(db_session, "restored")).license == CreativeCommons.CC0


async def test_correct_project_license(
    client: AsyncClient, ready: Draft, db_session: AsyncSession, queue: list[str]
) -> None:
    photo, original = ready
    path = f"/photos/{photo.id}"
    assert (await upload(client, photo, "colorized", PROJECT)).status_code == 303
    color = await get_version(db_session, "colorized")
    assert color.license == CreativeCommons.CC0
    url = f"{path}/versions/{color.id}"
    review = await client.post(url + "/review", data={"original_id": str(original.id)})
    assert review.status_code == 303
    checked = color.checked_against_original_at
    # Simulate a pre-existing BY original with a CC0 version, then edit its license.
    photo.rights_status = RightsStatus.CREATIVE_COMMONS
    photo.license = CreativeCommons.BY
    await db_session.commit()
    fields = {
        "source": str(photo.archival_source_id),
        "alt_text": photo.alt_text,
        "basis": "open_license",
        "rights_status": "creative_commons",
        "license": "CC-BY-SA-2.0",
    }
    assert (await save_draft(client, path + "/edit", fields)).status_code == 303
    detail = await client.get(path)
    assert "license is incompatible" in detail.text and "Update license" in detail.text
    assert path in (await client.get("/photos?missing=version_license")).text
    refused = await client.post(path + "/publish")
    assert refused.status_code == 422 and f'href="{path}#version-{color.id}"' in refused.text
    correction = url + "/license"
    assert (await client.post(correction, data={"license": "CC-BY-4.0"})).status_code == 422
    assert color.license == CreativeCommons.CC0 and not photo.is_public and not queue
    valid = {"license": "CC-BY-SA-3.0"}
    assert (await client.post(correction, data=valid)).status_code == 303
    assert (await client.post(correction, data=valid)).status_code == 409
    assert (
        color.license == CreativeCommons.BY_SA_3_0 and color.checked_against_original_at == checked
    )
    assert "license is incompatible" not in (await client.get(path)).text
    assert path not in (await client.get("/photos?missing=version_license")).text
    assert (await client.post(path + "/publish")).status_code == 303
    await run_jobs(queue)
    assert color.derivative_status == DerivativeStatus.READY


async def test_incompatible_public_version_retired(
    client: AsyncClient, ready: Draft, db_session: AsyncSession, queue: list[str]
) -> None:
    photo, original = ready
    path = f"/photos/{photo.id}"
    fields = dict(PROJECT, label="manual")
    assert (await upload(client, photo, "restored", fields)).status_code == 303
    version = await get_version(db_session, "restored")
    assert (await client.post(path + "/publish")).status_code == 303
    await run_jobs(queue)
    files = get_storage().namespace("pontiac")
    key = version.derivative_keys["thumb"]
    assert await files.exists(key)
    photo.rights_status = RightsStatus.CREATIVE_COMMONS
    photo.license = CreativeCommons.BY_SA
    await db_session.commit()
    assert version.license == CreativeCommons.CC0 and not version.derivative_keys
    assert queue == [str(version.id)]
    queue.clear()  # A lost enqueue must also be recovered.
    await unwrap(reconcile_web_images.run)()
    assert queue == [str(version.id)]
    await run_jobs(queue)
    assert not await files.exists(key) and original.derivative_keys
    assert (await client.post(path + "/regenerate")).status_code == 303
    assert queue == [str(original.id)]
    url = f"{path}/versions/{version.id}/license"
    assert (await client.post(url, data={"license": "CC-BY-SA-4.0"})).status_code == 303
    await run_jobs(queue)
    assert await files.exists(key)


async def test_defaults_order_and_delete(
    client: AsyncClient, ready: Draft, db_session: AsyncSession
) -> None:
    photo, original = ready
    path = f"/photos/{photo.id}"
    assert (await upload(client, photo, "colorized", PROJECT)).status_code == 303
    color = await get_version(db_session, "colorized")
    get_settings().derivative_license = CreativeCommons.BY
    assert (await upload(client, photo, "restored", PROJECT)).status_code == 303
    restored = await get_version(db_session, "restored")
    await db_session.refresh(color)
    assert color.license == CreativeCommons.CC0 and restored.license == CreativeCommons.BY
    assert color.sort_order < restored.sort_order
    move = f"{path}/versions/{restored.id}/move"
    assert (await client.post(move, data={"direction": "up"})).status_code == 303
    assert restored.sort_order < color.sort_order
    detail = (await client.get(path)).text
    assert detail.index(str(restored.id)) < detail.index(str(color.id))
    files = get_storage().namespace("pontiac")
    assert (await client.post(f"{path}/versions/{original.id}/delete")).status_code == 404
    assert (await upload(client, photo, "original", {})).status_code == 422
    assert (await upload(client, photo, "original", {}, old=color)).status_code == 404
    assert (await upload(client, photo, "restored", PROJECT, old=original)).status_code == 404
    assert (await upload(client, photo, "original", {}, old=original)).status_code == 422
    downloaded = await files.get(restored.storage_key)
    result = await client.post(
        f"/photos?replace={original.id}", headers=CONFIRMED, content=downloaded
    )
    assert result.status_code == 422 and "cannot replace" in result.text
    assert await files.exists(original.storage_key)
    delete = f"{path}/versions/{color.id}/delete"
    assert (await client.get(delete)).status_code == 200
    assert (await client.post(delete)).status_code == 303
    assert not await files.exists(color.storage_key) and not await files.exists(color.thumbnail_key)
    assert await files.exists(restored.storage_key) and await files.exists(original.storage_key)
    assert await db_session.scalar(
        select(ActivityEntry).where(
            ActivityEntry.entity_id == color.id, ActivityEntry.action == ActivityAction.DELETED
        )
    )


@pytest.mark.parametrize("replace", [True, False])
async def test_retry_retired_image(
    client: AsyncClient,
    draft: Draft,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    replace: bool,
) -> None:
    photo, original = draft
    files = get_storage().namespace("pontiac")
    if replace:
        retired = original
    else:
        assert (await upload(client, photo, "present_day", TODAY)).status_code == 303
        retired = await get_version(db_session, "present_day")

    delete = files.storage.delete

    async def locked(key: str) -> None:
        if key == files.key(retired.storage_key):
            raise PermissionError("download in progress")
        await delete(key)

    with monkeypatch.context() as patch:
        patch.setattr(files.storage, "delete", locked)
        if replace:
            response = await upload(client, photo, "original", {}, old=original)
        else:
            response = await client.post(f"/photos/{photo.id}/versions/{retired.id}/delete")
        assert response.status_code == 303
        await unwrap(reconcile_web_images.run)()
        assert await files.exists(retired.storage_key)
        assert not await files.exists(retired.thumbnail_key)

    retry = AsyncMock(wraps=delete)
    monkeypatch.setattr(files.storage, "delete", retry)
    await unwrap(reconcile_web_images.run)()
    await unwrap(reconcile_web_images.run)()
    retry.assert_awaited_once_with(files.key(retired.storage_key))
    assert not await files.exists(retired.storage_key)
    active = await get_version(db_session, "original")
    assert await files.exists(active.storage_key) and await files.exists(active.thumbnail_key)


async def test_invalid_version_actions(
    client: AsyncClient, ready: Draft, db_session: AsyncSession
) -> None:
    photo, original = ready
    path = f"/photos/{photo.id}/versions"
    assert (await upload(client, photo, "present_day", TODAY)).status_code == 303
    today = await get_version(db_session, "present_day")
    review = f"{path}/{today.id}/review"
    data = {"original_id": str(original.id)}
    assert (await client.get(review)).status_code == 404
    assert (await client.post(review, data=data)).status_code == 404
    for asset, code in [(original, 404), (today, 409)]:
        response = await client.post(f"{path}/{asset.id}/move", data={"direction": "down"})
        assert response.status_code == code
    assert (await upload(client, photo, "colorized", PROJECT)).status_code == 303
    color = await get_version(db_session, "colorized")
    review = f"{path}/{color.id}/review"
    fake = await client.post(review, data={"original_id": str(today.id)})
    assert fake.status_code == 409
    photo.use_permission.scope = PermissionScope.DISPLAY_ONLY
    await db_session.commit()
    assert (await client.post(review, data=data)).status_code == 403
    assert color.checked_against_original_at is None


@pytest.mark.parametrize("kind", ["colorized", "restored"])
@pytest.mark.parametrize("backfilled", [True, False])
async def test_altered_admin_thumbnail_cannot_replace_original(
    client: AsyncClient,
    ready: Draft,
    db_session: AsyncSession,
    queue: list[str],
    kind: str,
    backfilled: bool,
) -> None:
    photo, original = ready
    path = f"/photos/{photo.id}"
    files = get_storage().namespace("pontiac")
    original_data = await files.get(original.storage_key)
    assert (await upload(client, photo, kind, PROJECT, width=1024)).status_code == 303
    asset = await get_version(db_session, kind)
    review = f"{path}/versions/{asset.id}/review"
    assert (await client.post(review, data={"original_id": str(original.id)})).status_code == 303
    checked_at = asset.checked_against_original_at
    assert checked_at is not None

    thumbnail = await client.get(f"{path}/thumbnail?version={asset.id}")
    assert thumbnail.status_code == 200
    assert thumbnail.content == await files.get(asset.thumbnail_key)
    assert thumbnail.content != await files.get(asset.storage_key)
    assert asset.thumbnail_checksum == hashlib.sha256(thumbnail.content).hexdigest()
    if not backfilled:
        # Simulate restoring a thumbnail that was missing during migration.
        asset.thumbnail_checksum = None
        await db_session.commit()
    initial_size = await files.size()
    result = await client.post(
        f"/photos?replace={original.id}", headers=CONFIRMED, content=thumbnail.content
    )
    assert result.status_code == 422 and "cannot replace" in result.text
    assert (await get_version(db_session, "original")).id == original.id
    assert await files.get(original.storage_key) == original_data
    assert await files.size() == initial_size
    await db_session.refresh(asset)
    assert asset.checked_against_original_at == checked_at
    assert asset.checked_against_original_by == photo.created_by
    assert not queue


@pytest.mark.parametrize("kind", ["colorized", "restored"])
async def test_altered_web_copies_cannot_replace_original(
    client: AsyncClient, ready: Draft, db_session: AsyncSession, queue: list[str], kind: str
) -> None:
    photo, original = ready
    path = f"/photos/{photo.id}"
    files = get_storage().namespace("pontiac")
    original_data = await files.get(original.storage_key)
    assert (await upload(client, photo, kind, PROJECT, width=1024)).status_code == 303
    asset = await get_version(db_session, kind)
    review = f"{path}/versions/{asset.id}/review"
    assert (await client.post(review, data={"original_id": str(original.id)})).status_code == 303
    assert (await client.post(path + "/publish")).status_code == 303
    await run_jobs(queue)
    checked_at = asset.checked_against_original_at
    assert checked_at is not None

    private = await files.get(asset.storage_key)
    initial_size = await files.size()
    for label in ("1024", "640", "320", "thumb", "og"):
        downloaded = await files.get(asset.derivative_keys[label])
        assert downloaded != private
        result = await client.post(
            f"/photos?replace={original.id}", headers=CONFIRMED, content=downloaded
        )
        assert result.status_code == 422
        assert "A restored or colorized image cannot replace the original." in result.text

    assert await files.size() == initial_size
    assert photo.is_public and not queue

    # A previously downloaded copy still belongs to the same altered version.
    saved = await files.get(asset.derivative_keys["1024"])
    assert (await client.post(path + "/unpublish")).status_code == 303
    await run_jobs(queue)
    assert not asset.derivative_keys and (await files.size()).public == 0
    result = await client.post(f"/photos?replace={original.id}", headers=CONFIRMED, content=saved)
    assert result.status_code == 422 and "cannot replace" in result.text
    assert (await get_version(db_session, "original")).id == original.id
    assert await files.get(original.storage_key) == original_data
    await db_session.refresh(asset)
    assert asset.checked_against_original_at == checked_at
    assert asset.checked_against_original_by == photo.created_by
    assert not queue


async def test_version_web_copy_failure_and_retry(
    client: AsyncClient, ready: Draft, db_session: AsyncSession, queue: list[str]
) -> None:
    photo, original = ready
    path = f"/photos/{photo.id}"
    assert (await client.post(path + "/publish")).status_code == 303
    await run_jobs(queue)
    assert (await upload(client, photo, "present_day", TODAY)).status_code == 303
    today = await get_version(db_session, "present_day")

    def version_section(html: str) -> str:
        marker = f'id="version-{today.id}"'
        assert marker in html
        return html.partition(marker)[2].partition("</section>")[0]

    files = get_storage().namespace("pontiac")
    source = today.storage_key
    data = await files.get(source)
    await files.delete(source)
    with pytest.raises(NotFoundError):
        await run_jobs(queue)
    await files.put(source, data, content_type="image/webp")
    await db_session.refresh(original)
    await db_session.refresh(today)
    assert original.derivative_status == DerivativeStatus.READY
    assert today.derivative_status == DerivativeStatus.FAILED
    detail = (await client.get(path)).text
    failed = version_section(detail)
    assert 'role="alert"' in failed and "Could not generate web copies of this version." in failed
    assert "Could not generate web copies of the original." not in detail
    assert "Preparing web copies" not in detail

    assert (await client.post(path + "/regenerate")).status_code == 303
    pending = version_section((await client.get(path)).text)
    assert 'role="status"' in pending and "Preparing web copies" in pending
    assert 'role="alert"' not in pending
    await run_jobs(queue)
    assert today.derivative_status == DerivativeStatus.READY
    assert await files.exists(today.derivative_keys["thumb"])
    regenerated = version_section((await client.get(path)).text)
    assert 'role="alert"' not in regenerated and 'role="status"' not in regenerated


async def test_live_replacements_and_review(
    client: AsyncClient, ready: Draft, db_session: AsyncSession, queue: list[str]
) -> None:
    photo, original = ready
    path = f"/photos/{photo.id}"
    files = get_storage().namespace("pontiac")
    assert (await client.post(path + "/publish")).status_code == 303
    await run_jobs(queue)
    assets = []
    for kind in ("colorized", "restored"):
        assert (await upload(client, photo, kind, PROJECT)).status_code == 303
        assets.append(await get_version(db_session, kind))
    detail = (await client.get(path)).text
    assert detail.count("Private until checked against the original") == 2
    assert "Preparing web copies" not in detail
    await unwrap(reconcile_web_images.run)()
    assert not queue
    assert (await client.post(path + "/regenerate")).status_code == 303
    assert queue == [str(original.id)]
    await run_jobs(queue + [str(asset.id) for asset in assets])
    queue.clear()
    for asset in assets:
        assert not asset.derivative_keys
        url = f"{path}/versions/{asset.id}/review"
        assert (await client.post(url, data={"original_id": str(original.id)})).status_code == 303
    detail = (await client.get(path)).text
    assert "Private until checked against the original" not in detail
    assert detail.count("Preparing web copies") == 2
    await run_jobs(queue)
    old_files = [v.derivative_keys["thumb"] for v in [original, *assets]]
    result = await upload(client, photo, "original", {}, old=original, width=640)
    assert result.status_code == 303
    current = await get_version(db_session, "original")
    assert current.id != original.id and not await files.exists(original.storage_key)
    assert photo.is_public
    queue.clear()  # Even a lost enqueue must remove invalidated copies.
    await unwrap(reconcile_web_images.run)()
    await run_jobs(queue)
    assert current.web_widths and all([not await files.exists(k) for k in old_files])
    for asset in assets:
        assert asset.checked_against_original_by is asset.checked_against_original_at is None
        assert not asset.derivative_keys
        url = f"{path}/versions/{asset.id}/review"
        assert (await client.post(url, data={"original_id": str(original.id)})).status_code == 404
        assert (await client.post(url, data={"original_id": str(current.id)})).status_code == 303
    await run_jobs(queue)
    color = assets[0]
    old_thumb = color.derivative_keys["thumb"]
    result = await upload(
        client, photo, "colorized", dict(PROJECT, license="CC-BY-SA-4.0"), old=color
    )
    assert result.status_code == 303
    replacement = await get_version(db_session, "colorized")
    assert replacement.id != color.id and replacement.sort_order == color.sort_order
    assert replacement.license == CreativeCommons.BY_SA
    assert replacement.checked_against_original_by is None
    await run_jobs(queue)
    assert not await files.exists(color.storage_key) and not await files.exists(old_thumb)
    assert not replacement.web_widths and assets[1].web_widths


async def test_present_day_confirmation_scope_and_move(
    client: AsyncClient, draft: Draft, db_session: AsyncSession
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}"
    original_time = photo.sharing_confirmed_at
    result = await client.post(
        f"/photos?photo_id={photo.id}&kind=present_day",
        headers={"X-Version-Details": urlencode(TODAY)},
        content=scan(),
    )
    assert result.status_code == 422
    for key in TODAY:
        assert (
            await upload(client, photo, "present_day", dict(TODAY, **{key: ""}))
        ).status_code == 422
    assert (await upload(client, photo, "present_day", TODAY)).status_code == 303
    asset = await get_version(db_session, "present_day")
    assert asset.capture_date == date(2026, 1, 5) and asset.credit == "Artist & co."
    assert asset.sharing_confirmed_at > original_time == photo.sharing_confirmed_at
    assert asset.sharing_confirmed_by == photo.created_by
    delete = f"{path}/versions/{asset.id}/delete"
    db_session.add(PhotoMove(photograph_id=photo.id, source="previous"))
    await db_session.commit()
    assert (await client.post(delete)).status_code == 409
    assert (await upload(client, photo, "present_day", TODAY, old=asset)).status_code == 422
    other = await add_municipality(db_session, "dwight")
    user = (await db_session.scalars(select(User))).one()
    user.role = UserRole.REPRESENTATIVE
    user.municipality_id = other.id
    await db_session.commit()
    assert (await client.post(delete)).status_code == 404
    assert (await client.get(path + "/versions/new?kind=present_day")).status_code == 404
    assert (await upload(client, photo, "present_day", TODAY)).status_code == 404
