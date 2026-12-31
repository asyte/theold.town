"""The public map feed, including publication and web image transitions."""

from datetime import date

import pytest
from dbsupport import add_municipality
from geoalchemy2 import WKTElement
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from test_photo_publication import Draft, ready, version
from test_photo_upload import TOWN, client
from test_web_images import draft, queue, run_jobs

from app.config import get_settings
from app.db import SRID, utc_now
from app.hosts import preview_token
from app.models.municipality import Municipality, MunicipalityStatus
from app.models.photo import (
    DatePrecision,
    GeographicLocation,
    ImageAsset,
    ImageKind,
    Photograph,
    PhotoStatus,
    SubjectStatus,
)
from app.rights import CreativeCommons, RightsStatus
from app.storage import get_storage

__all__ = ["client", "draft", "queue", "ready"]
pytestmark = pytest.mark.asyncio
FEED = "https://pontiac.theold.town/photos.geojson"


async def publish_town(db: AsyncSession) -> None:
    town = await db.get_one(Municipality, TOWN)
    town.status = MunicipalityStatus.PUBLISHED
    town.published_at = utc_now()
    await db.flush()


async def test_publication_and_revalidation(
    client: AsyncClient, ready: Draft, db_session: AsyncSession, queue: list[str]
) -> None:
    await publish_town(db_session)
    photo, original = ready
    path = f"/photos/{photo.id}"
    photo.title = "Station"
    photo.slug = "station"
    photo.date_start = date(1920, 1, 1)
    photo.date_end = date(1929, 12, 31)
    photo.date_precision = DatePrecision.DECADE
    photo.date_is_estimate = True
    location = await db_session.get_one(GeographicLocation, photo.id)
    location.camera = WKTElement("POINT(-83.28 42.64)", srid=SRID)
    location.bearing = 0
    location.field_of_view = 65
    await db_session.commit()

    empty = await client.get(FEED)
    assert empty.json() == {"type": "FeatureCollection", "features": []}
    assert (await client.post(path + "/publish")).status_code == 303
    pending = await client.get(FEED, headers={"If-None-Match": empty.headers["etag"]})
    assert pending.status_code == 200 and pending.headers["etag"] != empty.headers["etag"]
    assert pending.json()["features"][0]["properties"]["thumbnail_url"] is None
    await run_jobs(queue)
    result = await client.get(FEED, headers={"If-None-Match": pending.headers["etag"]})
    assert result.status_code == 200 and result.headers["etag"] != pending.headers["etag"]
    assert result.headers["content-type"] == "application/geo+json"
    assert result.headers["cache-control"] == "public, no-cache"
    files = get_storage().namespace("pontiac")
    assert result.json() == {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [-83.291, 42.63891234]},
                "properties": {
                    "id": str(photo.id),
                    "title": "Station",
                    "subject_status": "unknown",
                    "date_start": "1920-01-01",
                    "date_end": "1929-12-31",
                    "date_precision": "decade",
                    "date_is_estimate": True,
                    "thumbnail_url": files.public_url(original.derivative_keys["thumb"]),
                    "photo_url": path + "-station",
                    "has_colorized": False,
                    "bearing": 0,
                    "fov": 65,
                    "ar_ready": True,
                },
            }
        ],
    }
    etag = result.headers["etag"]
    for validator in (etag, f'"old", W/{etag}', "*"):
        same = await client.get(FEED, headers={"If-None-Match": validator})
        assert same.status_code == 304 and same.content == b""
        assert same.headers["etag"] == etag
        assert same.headers["cache-control"] == result.headers["cache-control"]

    photo.subject_status = SubjectStatus.ALTERED
    await db_session.commit()
    changed = await client.get(FEED, headers={"If-None-Match": etag})
    assert changed.status_code == 200 and changed.headers["etag"] != etag
    assert changed.json()["features"][0]["properties"]["subject_status"] == "altered"
    etag = changed.headers["etag"]

    location.subject = WKTElement("POINT(-83.29 42.63)", srid=SRID)
    await db_session.commit()
    moved = await client.get(FEED, headers={"If-None-Match": etag})
    assert moved.headers["etag"] != etag
    assert moved.json()["features"][0]["geometry"]["coordinates"] == [-83.29, 42.63]
    photo.title = "Depot"
    await db_session.commit()
    edited = await client.get(FEED, headers={"If-None-Match": moved.headers["etag"]})
    assert edited.json()["features"][0]["properties"]["title"] == "Depot"
    assert (await client.post(path + "/unpublish")).status_code == 303
    removed = await client.get(FEED, headers={"If-None-Match": edited.headers["etag"]})
    assert removed.status_code == 200 and removed.json() == empty.json()


async def test_only_public_subjects_on_this_host(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    await publish_town(db_session)
    other = await add_municipality(db_session, "dwight")
    other.status = MunicipalityStatus.PUBLISHED
    other.published_at = utc_now()
    cases = [(TOWN, status) for status in PhotoStatus]
    cases.append((other.id, PhotoStatus.PUBLISHED))
    for town, status in cases:
        photo = Photograph(municipality_id=town, status=status, published_at=utc_now())
        db_session.add(photo)
        await db_session.flush()
        db_session.add(
            GeographicLocation(
                photograph_id=photo.id, subject=WKTElement("POINT(-83.3 42.6)", srid=SRID)
            )
        )
        if town == TOWN and status == PhotoStatus.PUBLISHED:
            public_id = str(photo.id)
    await db_session.commit()
    (feature,) = (await client.get(FEED)).json()["features"]
    props = feature["properties"]
    assert props["id"] == public_id and props["photo_url"] == f"/photos/{public_id}-photo"
    assert props["date_precision"] == "unknown" and props["date_start"] is None
    assert props["subject_status"] == "unknown"
    assert "bearing" not in props and "fov" not in props and not props["ar_ready"]
    assert (await client.get("https://theold.town/photos.geojson")).status_code == 404
    assert (await client.get("/photos.geojson")).status_code == 404


async def test_filters(client: AsyncClient, ready: Draft, db_session: AsyncSession) -> None:
    await publish_town(db_session)
    photo, _ = ready
    photo.status = PhotoStatus.PUBLISHED
    photo.published_at = utc_now()
    await db_session.commit()
    assert not (await client.get(FEED + "?from=1900")).json()["features"]
    photo.date_start = date(1912, 1, 1)
    photo.date_end = date(1922, 12, 31)
    photo.date_precision = DatePrecision.YEAR
    await db_session.commit()
    for query, expected in [
        ("to=1911", 0),
        ("to=1912", 1),
        ("from=1922", 1),
        ("from=1923", 0),
        ("from=1919&to=1919", 1),
        ("bbox=-83.291,42,-83,43&from=1922", 1),
        ("bbox=-83.291,42,-83,43&from=1923", 0),
        ("bbox=-83.29,42,-83,43", 0),
    ]:
        result = await client.get(FEED + "?" + query)
        assert len(result.json()["features"]) == expected, query
    for query in (
        "from=0",
        "to=10000",
        "from=1922&to=1912",
        "from=foo",
        "bbox=0,0,1",
        "bbox=0,0,181,20",
        "bbox=0,10,1,0",
        "bbox=nan,0,1,2",
    ):
        assert (await client.get(FEED + "?" + query)).status_code == 422, query


async def test_private_colorization_and_preview(
    client: AsyncClient, ready: Draft, db_session: AsyncSession, queue: list[str]
) -> None:
    photo, _ = ready
    assert (await client.post(f"/photos/{photo.id}/publish")).status_code == 303
    await run_jobs(queue)
    color = await version(db_session, ready, ImageKind.COLORIZED)
    await db_session.commit()
    assert (await client.get(FEED)).status_code == 404
    preview = FEED + "?preview=" + preview_token(TOWN, get_settings())
    result = await client.get(preview)
    assert result.headers["cache-control"] == "no-store"
    assert result.headers["x-robots-tag"] == "noindex"
    assert not result.json()["features"][0]["properties"]["has_colorized"]
    color.is_ai_generated = False
    color.checked_against_original_by = photo.created_by
    color.checked_against_original_at = utc_now()
    await db_session.commit()
    await run_jobs(queue)
    reviewed = await client.get(preview)
    assert reviewed.json()["features"][0]["properties"]["has_colorized"]

    # A legacy conflict must disappear even before the worker retires the web files.
    await db_session.execute(
        update(Photograph)
        .where(Photograph.id == photo.id)
        .values(rights_status=RightsStatus.CREATIVE_COMMONS, license=CreativeCommons.BY_SA_2_0)
    )
    await db_session.execute(
        update(ImageAsset)
        .where(ImageAsset.id == color.id)
        .values(
            made_by_project=True,
            rights_status=RightsStatus.CREATIVE_COMMONS,
            license=CreativeCommons.CC0,
        )
    )
    await db_session.commit()
    assert color.derivative_keys["thumb"]
    assert not (await client.get(preview)).json()["features"][0]["properties"]["has_colorized"]
