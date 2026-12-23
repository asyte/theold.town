"""The admin upload, storage and draft transaction, including tenant isolation."""

import hashlib
import re
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
import pyvips
from dbsupport import add_municipality
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import passwords
from app.config import get_settings
from app.db import get_session, utc_now
from app.main import create_app
from app.models.activity import ActivityAction, ActivityEntry
from app.models.photo import ImageAsset, ImageKind, Photograph, PhotoStatus
from app.models.user import User, UserRole
from app.storage import get_storage

pytestmark = pytest.mark.asyncio

PASSWORD = "copper kettle on the station stove"
TOWN = uuid.uuid4()
CONFIRMED = {"X-Sharing-Confirmed": "1"}


def token(page: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', page)
    assert match
    return match.group(1)


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    await add_municipality(db_session, "pontiac", TOWN)
    user = User(
        email="editor@example.org",
        display_name="Editor",
        role=UserRole.ADMIN,
        password_hash=passwords.hash_password_sync(PASSWORD),
    )
    db_session.add(user)
    await db_session.commit()
    app = create_app(get_settings())
    app.dependency_overrides[get_session] = lambda: db_session
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://admin.theold.town"
    ) as client:
        page = await client.get("/sign-in")
        signed_in = await client.post(
            "/sign-in",
            data={
                "csrf_token": token(page.text),
                "email": user.email,
                "password": PASSWORD,
            },
        )
        assert signed_in.status_code == 303
        client.headers["X-CSRF-Token"] = token((await client.get("/photos")).text)
        switch = await client.post("/municipality", data={"municipality": str(TOWN)})
        assert switch.status_code == 303
        yield client


async def test_draft_and_private_files(client: AsyncClient, db_session: AsyncSession) -> None:
    scan = pyvips.Image.black(6000, 1500, bands=3).jpegsave_buffer()
    transactions: list[bool] = []

    async def chunks() -> AsyncIterator[bytes]:
        middle = len(scan) // 2
        for chunk in (scan[:middle], scan[middle:]):
            transactions.append(db_session.in_transaction())
            yield chunk

    start = utc_now()
    result = await client.post(
        "/photos", headers={**CONFIRMED, "Content-Type": "text/plain"}, content=chunks()
    )
    assert result.status_code == 303
    assert transactions == [False, False]
    photo = (await db_session.scalars(select(Photograph))).one()
    assert photo.status == PhotoStatus.DRAFT
    assert photo.municipality_id == TOWN
    assert (
        photo.sharing_confirmed_by == photo.created_by == await db_session.scalar(select(User.id))
    )
    assert start <= photo.sharing_confirmed_at <= utc_now()
    assert photo.license is None and photo.rights_status is None
    asset = (await db_session.scalars(select(ImageAsset))).one()
    assert asset.photograph_id == photo.id and asset.kind == ImageKind.ORIGINAL
    assert asset.storage_key == f"originals/{photo.id}/{asset.id}.webp"
    assert asset.checksum == hashlib.sha256(scan).hexdigest()
    assert (asset.received_width, asset.received_height) == (6000, 1500)
    assert (asset.stored_width, asset.stored_height) == (2400, 600)
    entry = (await db_session.scalars(select(ActivityEntry))).one()
    assert entry.action == ActivityAction.UPLOADED and entry.entity_id == photo.id
    assert entry.actor_id == photo.created_by and entry.municipality_id == TOWN
    files = get_storage().namespace("pontiac")
    assert (await files.size()).public == 0
    path = result.headers["location"]
    page = await client.get(path)
    assert "6000\u00d71500" in page.text and "Replace image" in page.text
    download = await client.get(path + "/original?download=true")
    assert download.headers["content-disposition"].startswith("attachment")
    assert len(download.content) == asset.file_size
    assert download.headers["content-type"] == asset.mime_type == "image/webp"
    for suffix, key in [("/original", asset.storage_key), ("/thumbnail", asset.thumbnail_key)]:
        response = await client.get(path + suffix)
        assert response.content == await files.get(key)
        assert response.headers["cache-control"] == "private, no-store"
        assert (await client.get("https://theold.town" + path + suffix)).status_code == 404
        assert (await client.get("https://theold.town/media/" + files.key(key))).status_code == 404

    get_settings().max_image_edge = 900
    transactions.clear()
    replaced = await client.post(f"/photos?replace={asset.id}", headers=CONFIRMED, content=chunks())
    assert replaced.headers["location"] == path
    assert transactions == [False, False]
    new = (await db_session.scalars(select(ImageAsset))).one()
    assert new.id != asset.id and new.stored_width == 900
    assert not await files.exists(asset.storage_key)
    assert not await files.exists(asset.thumbnail_key)
    stale = await client.post(f"/photos?replace={asset.id}", headers=CONFIRMED, content=scan)
    assert stale.status_code == 404


async def test_refusals(client: AsyncClient, db_session: AsyncSession) -> None:
    scan = pyvips.Image.black(100, 100).pngsave_buffer()
    assert (await client.post("/photos", content=scan)).status_code == 422
    bad = await client.post(
        "/photos", headers={**CONFIRMED, "Content-Type": "image/jpeg"}, content=b"not a jpeg"
    )
    assert bad.status_code == 422
    get_settings().max_image_pixels = 9999
    bomb = await client.post("/photos", headers=CONFIRMED, content=scan)
    assert bomb.status_code == 422 and "too many pixels" in bomb.text
    get_settings().max_image_bytes = len(scan) - 1
    assert (await client.post("/photos", headers=CONFIRMED, content=scan)).status_code == 413
    del client.headers["X-CSRF-Token"]
    assert (await client.post("/photos", headers=CONFIRMED, content=scan)).status_code == 403
    assert await db_session.scalar(select(Photograph)) is None
    assert (await get_storage().namespace("pontiac").size()).total == 0


async def test_duplicate_is_local(client: AsyncClient, db_session: AsyncSession) -> None:
    other = await add_municipality(db_session, "dwight")
    scan = pyvips.Image.black(1200, 600).tiffsave_buffer()
    paths = []
    for town_id, duplicate in [(TOWN, False), (other.id, False), (TOWN, True)]:
        result = await client.post(
            f"/photos?municipality={town_id}", headers=CONFIRMED, content=scan
        )
        assert result.status_code == 303
        path = result.headers["location"]
        assert path not in paths
        paths.append(path)
        page = await client.get(path)
        assert ("exact file" in page.text) == duplicate
        assert "Replace image" in page.text

    user = (await db_session.scalars(select(User))).one()
    user.role = UserRole.REPRESENTATIVE
    user.municipality_id = TOWN
    await db_session.commit()
    assert (await client.get(paths[0] + "/original")).status_code == 200
    for suffix in ("", "/original", "/thumbnail"):
        assert (await client.get(paths[1] + suffix)).status_code == 404
    other_asset = await db_session.scalar(
        select(ImageAsset).join(Photograph).where(Photograph.municipality_id == other.id)
    )
    assert other_asset is not None
    assert (await client.get(f"{paths[0]}/original?version={other_asset.id}")).status_code == 404
    assert (await client.post(paths[1] + "/regenerate")).status_code == 404
    forbidden = await client.post(
        f"/photos?municipality={other.id}", headers=CONFIRMED, content=scan
    )
    assert forbidden.status_code == 404
