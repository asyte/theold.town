"""The municipality's server-rendered alternative to the map."""

import re
from html import unescape

import pytest
from dbsupport import add_municipality
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_photo_geojson import publish_town
from test_photo_upload import TOWN, client

from app.config import get_settings
from app.db import utc_now
from app.hosts import preview_token
from app.models.municipality import MunicipalityStatus
from app.models.photo import Photograph, PhotoStatus
from app.public import routes

__all__ = ["client"]
pytestmark = pytest.mark.asyncio
LIST = "https://pontiac.theold.town/photos"


async def test_public_list_scope(client: AsyncClient, db_session: AsyncSession) -> None:
    await publish_town(db_session)
    other = await add_municipality(db_session, "dwight")
    other.status = MunicipalityStatus.PUBLISHED
    other.published_at = utc_now()
    db_session.add(
        Photograph(municipality_id=other.id, status=PhotoStatus.PUBLISHED, published_at=utc_now())
    )
    for status in PhotoStatus:
        if status != PhotoStatus.PUBLISHED:
            db_session.add(Photograph(municipality_id=TOWN, status=status, published_at=utc_now()))
    await db_session.commit()
    empty = await client.get(LIST)
    assert empty.status_code == 200
    assert "No photos have been published yet." in empty.text
    assert 'href="/photos/' not in empty.text
    photo = Photograph(
        municipality_id=TOWN,
        status=PhotoStatus.PUBLISHED,
        published_at=utc_now(),
        slug="a/b",
        title="Station <west>",
    )
    db_session.add(photo)
    await db_session.commit()
    page = await client.get(LIST)
    assert re.findall(r'href="(/photos/[^"]+)"', page.text) == [f"/photos/{photo.id}-a%2Fb"]
    assert "Station &lt;west&gt;" in page.text and "Date unknown" in page.text
    assert 'rel="next"' not in page.text
    assert (await client.get(LIST + "?page=2")).status_code == 404
    assert (await client.get("https://theold.town/photos")).status_code == 404


async def test_pagination_and_preview(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routes, "PHOTOS_PER_PAGE", 2)
    now = utc_now()
    photos = [
        Photograph(municipality_id=TOWN, status=PhotoStatus.PUBLISHED, published_at=now)
        for _ in range(3)
    ]
    db_session.add_all(photos)
    await db_session.commit()
    paths = sorted(f"/photos/{photo.id}-photo" for photo in photos)
    assert (await client.get(LIST)).status_code == 404
    preview = "?preview=" + preview_token(TOWN, get_settings())
    first = await client.get(LIST + preview)
    assert first.headers["cache-control"] == "no-store"
    assert first.headers["x-robots-tag"] == "noindex"
    assert "Page 1 of 2" in first.text and "Untitled photo" in first.text
    assert re.findall(r'href="(/photos/[^"]+)"', first.text) == [p + preview for p in paths[:2]]
    link = re.search(r'href="([^"]+)" rel="next"', first.text)
    assert link
    second = await client.get(LIST + unescape(link[1]))
    assert "Page 2 of 2" in second.text and 'rel="next"' not in second.text
    assert re.findall(r'href="(/photos/[^"]+)"', second.text) == [paths[2] + preview]
    assert f'href="{LIST}?page=2"' in second.text
    back = re.search(r'href="([^"]+)" rel="prev"', second.text)
    assert back
    assert "Page 1 of 2" in (await client.get(LIST + unescape(back[1]))).text
