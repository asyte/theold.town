"""Placement through the numeric form, including the no-map fallback."""

import re

import pytest
from dbsupport import add_municipality
from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from test_photo_upload import TOWN, client
from test_web_images import draft, queue

from app.models.activity import ActivityAction, ActivityEntry
from app.models.photo import GeographicLocation, ImageAsset, Photograph, PhotoStatus
from app.models.user import User, UserRole

__all__ = ["client", "draft", "queue"]
pytestmark = pytest.mark.asyncio
type Draft = tuple[Photograph, ImageAsset]

SUBJECT = {"subject_lat": "42.63891234", "subject_lng": "-83.291"}
CAMERA = {"camera_lat": "42.638", "camera_lng": "-83.293"}


def revision(page: Response) -> str:
    match = re.search(r'name="placement_revision" value="([^"]+)"', page.text)
    assert match
    return match.group(1)


async def save_placement(
    client: AsyncClient, path: str, data: dict[str, str], *, follow_redirects: bool = False
) -> Response:
    fields = {"placement_revision": revision(await client.get(path)), **data}
    return await client.post(path, data=fields, follow_redirects=follow_redirects)


def checked(html: str, name: str) -> bool:
    checkbox = html.split(f'name="{name}"', 1)[1].split(">", 1)[0]
    return "checked" in checkbox


@pytest.mark.parametrize("location_estimated", [True, False])
@pytest.mark.parametrize("direction_estimated", [True, False])
async def test_placement_estimates(
    client: AsyncClient, draft: Draft, location_estimated: bool, direction_estimated: bool
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/placement"
    page = await client.get(path)
    assert checked(page.text, "location_is_estimate")
    assert checked(page.text, "direction_is_estimate")

    fields = {**SUBJECT, **CAMERA, "bearing": "90"}
    if location_estimated:
        fields["location_is_estimate"] = "1"
    if direction_estimated:
        fields["direction_is_estimate"] = "1"

    invalid = await client.post(
        path, data={**fields, "placement_revision": revision(page), "camera_lat": ""}
    )
    assert invalid.status_code == 422
    assert checked(invalid.text, "location_is_estimate") == location_estimated
    assert checked(invalid.text, "direction_is_estimate") == direction_estimated

    retry = await client.post(path, data={**fields, "placement_revision": revision(invalid)})
    assert retry.status_code == 303
    reopened = await client.get(path)
    assert checked(reopened.text, "location_is_estimate") == location_estimated
    assert checked(reopened.text, "direction_is_estimate") == direction_estimated


async def test_autosave_revisions_and_history(
    client: AsyncClient, draft: Draft, db_session: AsyncSession
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/placement"
    initial = revision(await client.get(path))

    async def post(token: str, **fields: str) -> Response:
        response = await client.post(
            path,
            data={"placement_revision": token, **SUBJECT, **fields},
            headers={"Accept": "application/json"},
        )
        assert response.headers["cache-control"] == "private, no-store"
        return response

    first = await post(initial, same_as_camera="1")
    token = first.json()["revision"]
    assert token == revision(await client.get(path)) != initial
    location = await db_session.get_one(GeographicLocation, photo.id)
    assert location.subject is not None and location.camera is None
    assert (await post(initial, **CAMERA)).status_code == 409
    invalid = await post(token, camera_lat="42")
    assert invalid.status_code == 422 and "camera_lng" in invalid.json()["errors"]

    second = await post(token, **CAMERA, same_as_camera="1", direction_is_estimate="1")
    assert location.camera is not None and location.camera == location.viewing_spot
    assert location.direction_is_estimate and not location.ar_ready
    assert location.bearing is location.field_of_view is None
    third = await post(second.json()["revision"], **CAMERA, bearing="-90", field_of_view="75")
    assert location.ar_ready and location.bearing == 270
    page = await client.get(path)
    assert third.json()["revision"] == revision(page)
    assert ">Placement saved.</p>" not in page.text
    cleared = await post(third.json()["revision"], **CAMERA, bearing="", field_of_view="75")
    assert cleared.status_code == 200 and not location.ar_ready
    assert location.bearing is None and location.field_of_view == 75
    assert (
        await db_session.scalar(
            select(func.count())
            .select_from(ActivityEntry)
            .filter_by(entity_type="geographic_location")
        )
        == 4
    )


async def test_first_placement_requires_current_revision(
    client: AsyncClient, draft: Draft, db_session: AsyncSession
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/placement"
    initial = revision(await client.get(path))
    assert (await client.post(path, data=SUBJECT)).status_code == 409
    assert await db_session.get(GeographicLocation, photo.id) is None

    # Saving the defaults still creates a location and invalidates the older tab.
    defaults = {
        "same_as_camera": "1",
        "tilt": "0",
        "location_is_estimate": "1",
        "direction_is_estimate": "1",
    }
    assert (await save_placement(client, path, defaults)).status_code == 303
    result = await client.post(path, data={"placement_revision": initial, **SUBJECT})
    assert result.status_code == 409
    assert 'value="42.63891234"' in result.text and 'value="-83.291"' in result.text
    assert 'name="placement_revision"' not in result.text
    assert (await db_session.get_one(GeographicLocation, photo.id)).subject is None


@pytest.mark.parametrize(
    "change",
    [{"subject_lat": "42.63891235"}, {"bearing": "0"}, {"same_as_camera": "1"}],
)
async def test_stale_placement_preserves_saved_fields_and_history(
    client: AsyncClient, draft: Draft, db_session: AsyncSession, change: dict[str, str]
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/placement"
    assert (await save_placement(client, path, SUBJECT)).status_code == 303
    older = revision(await client.get(path))
    assert (await save_placement(client, path, {**SUBJECT, **change})).status_code == 303
    current = revision(await client.get(path))
    history = set(await db_session.scalars(select(ActivityEntry.id)))

    fields = {"placement_revision": older, **CAMERA, "accuracy_metres": "20"}
    result = await client.post(path, data=fields)
    assert result.status_code == 409
    assert result.headers["cache-control"] == "private, no-store"
    assert 'value="42.638"' in result.text and 'value="-83.293"' in result.text
    assert 'name="placement_revision"' not in result.text
    assert revision(await client.get(path)) == current
    assert set(await db_session.scalars(select(ActivityEntry.id))) == history


async def test_numeric_placement_and_history(
    client: AsyncClient, draft: Draft, db_session: AsyncSession
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/placement"
    page = await client.get(path)
    assert page.headers["cache-control"] == "private, no-store"
    assert "No map is available" in page.text and f"/photos/{photo.id}/thumbnail" in page.text
    data = {
        **SUBJECT,
        **CAMERA,
        "viewing_spot_lat": "42.639",
        "viewing_spot_lng": "-83.295",
        "bearing": "-361.5",
        "field_of_view": "120",
        "tilt": "-7.5",
        "accuracy_metres": "0.5",
        "direction_is_estimate": "1",
        "location_is_estimate": "1",
    }
    for _ in range(2):
        result = await save_placement(client, path, data)
        assert result.status_code == 303 and result.headers["location"] == path
    location = await db_session.get_one(GeographicLocation, photo.id)
    assert location.ar_ready and location.direction_is_estimate and location.location_is_estimate
    assert (location.bearing, location.field_of_view, location.tilt, location.accuracy_metres) == (
        358.5,
        120,
        -7.5,
        0.5,
    )
    coordinates = (
        await db_session.execute(
            select(
                func.ST_AsText(GeographicLocation.subject),
                func.ST_AsText(GeographicLocation.camera),
                func.ST_AsText(GeographicLocation.viewing_spot),
                func.ST_SRID(GeographicLocation.subject),
            )
        )
    ).one()
    assert tuple(coordinates) == (
        "POINT(-83.291 42.63891234)",
        "POINT(-83.293 42.638)",
        "POINT(-83.295 42.639)",
        4326,
    )
    page = await client.get(path)
    assert 'value="42.63891234"' in page.text and 'value="358.5"' in page.text
    data["bearing"] = "720"
    assert (await save_placement(client, path, data)).status_code == 303
    assert location.bearing == 0 and location.ar_ready
    entries = list(
        await db_session.scalars(
            select(ActivityEntry)
            .filter_by(entity_type="geographic_location")
            .order_by(ActivityEntry.created_at)
        )
    )
    created, edited = entries
    assert created.action == ActivityAction.CREATED and created.entity_id == photo.id
    assert created.municipality_id == TOWN and created.actor_id == photo.created_by
    assert edited.before == {"bearing": 358.5} and edited.after == {"bearing": 0}


async def test_unknowns_and_independent_points(
    client: AsyncClient, draft: Draft, db_session: AsyncSession
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/placement"

    async def save(**fields: str) -> GeographicLocation:
        assert (await save_placement(client, path, fields)).status_code == 303
        return await db_session.get_one(GeographicLocation, photo.id)

    location = await save(**SUBJECT)
    assert location.subject is not None and location.camera is location.viewing_spot is None
    assert not location.ar_ready and location.field_of_view is location.bearing is None
    assert location.tilt == 0 and location.accuracy_metres is None
    await save(**CAMERA, same_as_camera="1")
    assert location.camera == location.viewing_spot and location.subject is None
    assert not location.ar_ready
    await save(**SUBJECT, **CAMERA, bearing="360", field_of_view="10")
    assert location.ar_ready and location.bearing == 0 and location.field_of_view == 10
    await save(**SUBJECT, **CAMERA, bearing="0", viewing_spot_lat="", viewing_spot_lng="")
    assert location.viewing_spot is None and location.ar_ready
    assert not checked((await client.get(path)).text, "same_as_camera")
    await save(**SUBJECT, **CAMERA, bearing="")
    assert not location.ar_ready and location.camera is not None
    await save(**SUBJECT, bearing="345", viewing_spot_lat="0", viewing_spot_lng="0")
    assert not location.ar_ready and location.camera is None
    assert location.viewing_spot is not None and location.subject is not None


async def test_viewing_spot_link_survives_edits(
    client: AsyncClient, draft: Draft, db_session: AsyncSession
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/placement"
    assert checked((await client.get(path)).text, "same_as_camera")

    async def save(*, linked: bool, **fields: str) -> GeographicLocation:
        page = await save_placement(client, path, fields, follow_redirects=True)
        assert page.status_code == 200
        assert checked(page.text, "same_as_camera") == linked
        return await db_session.get_one(GeographicLocation, photo.id)

    blank = {"viewing_spot_lat": "", "viewing_spot_lng": ""}
    await save(linked=True, same_as_camera="1", **blank)
    await save(linked=False, **blank)
    location = await save(linked=False, **CAMERA)
    assert location.camera is not None and location.viewing_spot is None

    spot = {"viewing_spot_lat": CAMERA["camera_lat"], "viewing_spot_lng": CAMERA["camera_lng"]}
    await save(linked=False, **CAMERA, **spot)
    original = location.camera
    assert location.viewing_spot == original
    moved = {**CAMERA, "camera_lat": "42.64"}
    await save(linked=False, **moved, **spot)
    assert location.camera != original and location.viewing_spot == original

    await save(linked=True, same_as_camera="1", **moved, **spot)
    assert location.viewing_spot == location.camera
    await save(linked=True, same_as_camera="1", **CAMERA)
    assert location.viewing_spot == location.camera == original
    await save(linked=False, same_as_camera="1", **spot)
    assert location.camera is None and location.viewing_spot == original


async def test_invalid_values(client: AsyncClient, draft: Draft, db_session: AsyncSession) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/placement"
    assert (await save_placement(client, path, SUBJECT)).status_code == 303
    current = revision(await client.get(path))
    for key, value in [
        ("subject_lat", "90.1"),
        ("subject_lng", "-181"),
        ("bearing", "NaN"),
        ("field_of_view", "9.99"),
        ("field_of_view", "120.1"),
        ("tilt", "-91"),
        ("tilt", "east"),
        ("accuracy_metres", "inf"),
        ("accuracy_metres", "-1"),
        ("camera_lat", ""),
        ("camera_lng", ""),
    ]:
        fields = {"placement_revision": current, **SUBJECT, **CAMERA, key: value}
        result = await client.post(path, data=fields)
        assert result.status_code == 422
        assert revision(result) == current
        angle_error = key in {"bearing", "field_of_view", "tilt"}
        assert ("<details open>" in result.text) == angle_error
        assert f'href="#{key.replace("_", "-")}"' in result.text
        assert 'value="42.638"' in result.text or 'value="-83.293"' in result.text
    location = await db_session.get_one(GeographicLocation, photo.id)
    assert location.camera is None and location.subject is not None


async def test_draft_scope(client: AsyncClient, draft: Draft, db_session: AsyncSession) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}/placement"
    assert (await client.get("https://theold.town" + path)).status_code == 404
    user = (await db_session.scalars(select(User))).one()
    other = await add_municipality(db_session, "dwight")
    user.role = UserRole.REPRESENTATIVE
    user.municipality_id = other.id
    await db_session.commit()
    assert (await client.get(path)).status_code == 404
    assert (await client.post(path, data=SUBJECT)).status_code == 404
    user.municipality_id = TOWN
    await db_session.commit()
    assert (await client.get(path)).status_code == 200
    photo.status = PhotoStatus.ARCHIVED
    await db_session.commit()
    assert (await client.get(path)).status_code == 404
    assert (await client.post(path, data=SUBJECT)).status_code == 404
    assert await db_session.get(GeographicLocation, photo.id) is None
