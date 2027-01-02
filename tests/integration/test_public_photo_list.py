"""The municipality's server-rendered alternative to the map."""

import re
from datetime import date
from html import unescape

import pytest
from dbsupport import add_municipality
from geoalchemy2 import WKTElement
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_photo_geojson import FEED, publish_town
from test_photo_upload import TOWN, client

from app.config import get_settings
from app.db import utc_now
from app.hosts import preview_token
from app.models.municipality import MunicipalityStatus
from app.models.photo import DatePrecision, GeographicLocation, Photograph, PhotoStatus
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
    assert "Include undated photos (0)" in empty.text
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


async def test_date_filters_match_the_map(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await publish_town(db_session)
    photos = [
        Photograph(
            title="Exact",
            date_start=date(1929, 12, 31),
            date_end=date(1929, 12, 31),
            date_precision=DatePrecision.DAY,
        ),
        Photograph(
            title="Range",
            date_start=date(1915, 1, 1),
            date_end=date(1932, 12, 31),
            date_precision=DatePrecision.YEAR,
        ),
        Photograph(
            title="Decade",
            date_start=date(1940, 1, 1),
            date_end=date(1949, 12, 31),
            date_precision=DatePrecision.DECADE,
        ),
        Photograph(title="Unknown"),
    ]
    for photo in photos:
        photo.municipality_id = TOWN
        photo.status = PhotoStatus.PUBLISHED
        photo.published_at = utc_now()
        db_session.add(photo)
        await db_session.flush()
        db_session.add(
            GeographicLocation(
                photograph_id=photo.id, subject=WKTElement("POINT(-83.3 42.6)", srid=4326)
            )
        )
    await db_session.commit()

    for query, titles in [
        ("from=1920&to=1929&undated=1", {"Exact", "Range", "Unknown"}),
        ("from=1920&to=1929&undated=0", {"Exact", "Range"}),
        ("from=1920&to=1920&undated=0", {"Range"}),
        ("from=1949&undated=0", {"Decade"}),
        ("to=1915&undated=0", {"Range"}),
        ("undated=0", {"Exact", "Range", "Decade"}),
        ("from=1950&undated=0", set()),
    ]:
        feed = await client.get(FEED + "?" + query)
        assert {f["properties"]["title"] for f in feed.json()["features"]} == titles
        page = await client.get(LIST + "?" + query.removesuffix("&undated=1"))
        assert page.status_code == 200
        assert set(re.findall(r"<strong>(.*?)</strong>", page.text)) == titles
        assert "Include undated photos (1)" in page.text
        assert re.findall(r">(\d+s)</a>", page.text) == ["1910s", "1920s", "1930s", "1940s"]
        if not titles:
            assert "No photos match these dates." in page.text

    monkeypatch.setattr(routes, "PHOTOS_PER_PAGE", 1)
    first = await client.get(LIST + "?from=1920&to=1929&undated=0")
    assert "Page 1 of 2" in first.text
    link = re.search(r'href="([^"]+)" rel="next"', first.text)
    assert link
    second = await client.get(LIST + unescape(link[1]))
    assert "Page 2 of 2" in second.text
    assert set(re.findall(r"<strong>(.*?)</strong>", first.text + second.text)) == {
        "Exact",
        "Range",
    }
    assert 'href="/?from=1920&amp;to=1929&amp;undated=0#map"' in second.text

    for path in (LIST, "https://pontiac.theold.town/"):
        for invalid in ("from=0", "to=10000", "from=abc"):
            assert (await client.get(path + "?" + invalid)).status_code == 422
        assert (await client.get(path + "?from=&to=1920")).status_code == 200


async def test_reversed_year_links(client: AsyncClient, db_session: AsyncSession) -> None:
    await publish_town(db_session)
    query = "?from=1930&to=1920"
    feed = await client.get(FEED + query)
    assert feed.status_code == 422
    assert feed.json() == {"detail": "from > to"}
    for path in (LIST, "https://pontiac.theold.town/"):
        page = await client.get(path + query)
        assert page.status_code == 422
        assert page.headers["content-type"].startswith("text/html")
        assert "The start year must be the same as or earlier than the end year." in page.text
        assert 'name="from" value="1930"' in page.text
        assert 'name="to" value="1920"' in page.text
        assert 'href="/photos"' in page.text
        assert 'href="/#map"' in page.text
        assert (await client.get(path + "?from=1920&to=1920")).status_code == 200
