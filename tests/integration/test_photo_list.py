"""Find work, preview a private draft and choose a municipality cover."""

import re
import uuid
from html import unescape

import pytest
from dbsupport import add_municipality
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_municipalities import PONTIAC_FORM, post_form, profile_revision
from test_photo import _asset
from test_photo_edit import save_draft
from test_photo_placement import CAMERA, SUBJECT, save_placement
from test_photo_publication import Draft, ready
from test_photo_upload import TOWN, client
from test_photo_versions import TODAY, get_version, upload
from test_web_images import draft, queue

from app.admin import photo_list
from app.db import utc_now
from app.models.municipality import Municipality
from app.models.photo import GeographicLocation, ImageKind, Photograph, PhotoStatus
from app.models.user import User, UserRole
from app.rights import CreativeCommons, RightsStatus

__all__ = ["client", "draft", "queue", "ready"]
pytestmark = pytest.mark.asyncio


async def listing(client: AsyncClient, **params: str) -> str:
    page = await client.get("/photos", params=params)
    assert page.status_code == 200
    assert page.headers["cache-control"] == "private, no-store"
    return page.text


async def test_filter_by_exact_license(
    client: AsyncClient, draft: Draft, db_session: AsyncSession
) -> None:
    station, _ = draft
    station.rights_status = RightsStatus.CREATIVE_COMMONS
    station.license = CreativeCommons.BY_SA_2_0
    market = Photograph(
        municipality_id=TOWN,
        rights_status=RightsStatus.CREATIVE_COMMONS,
        license=CreativeCommons.BY_SA,
    )
    db_session.add(market)
    await db_session.commit()
    page = await listing(client, license="CC-BY-SA-2.0")
    assert '<option value="CC-BY-SA-2.0" selected>CC BY-SA 2.0</option>' in page
    assert str(station.id) in page and str(market.id) not in page
    assert "2 photos" in await listing(client, license="unsupported")


async def test_filters_and_search(
    client: AsyncClient, ready: Draft, db_session: AsyncSession
) -> None:
    station, _ = ready
    station.title = "Railway station"
    station.historical_address = "12 Main St"
    station.current_address = "42 Park Avenue"
    path = f"/photos/{station.id}"
    placement = {**SUBJECT, **CAMERA, "bearing": "0"}
    assert (await save_placement(client, path + "/placement", placement)).status_code == 303
    assert (await client.post(path + "/publish")).status_code == 303
    market = Photograph(municipality_id=TOWN, title="Market 50%")
    db_session.add(market)
    await db_session.flush()
    db_session.add_all(
        [
            _asset(market, ImageKind.ORIGINAL),
            _asset(market, ImageKind.COLORIZED),
            _asset(market, ImageKind.COLORIZED),
            GeographicLocation(photograph_id=market.id),
        ]
    )
    await db_session.commit()

    page = await listing(client)
    assert 'href="?status=draft&amp;located=no"' in page
    assert f"{path}/thumbnail" in page and "2 photos" in page
    assert "Railway station</span> Published" in page
    assert "Market 50%</span> Draft" in page
    assert "<table" not in page and "photo-list__badge" not in page
    for sort in photo_list.SORTS:
        assert path in await listing(client, sort=sort)
    for params in [
        {"status": "draft", "located": "no"},
        {"colorized": "yes"},
        {"q": "%"},
        *(
            {"missing": key}
            for key in (
                "rights",
                "source",
                "permission",
                "alt_text",
                "subject",
                "sharing",
                "derivatives",
                "label",
                "review",
                "any",
            )
        ),
    ]:
        result = await listing(client, **params)
        assert str(station.id) not in result
        assert result.count(f"/photos/{market.id}/thumbnail") == 1
    for params in [
        {"status": "published"},
        {"located": "yes"},
        {"colorized": "no"},
        {"q": " statION "},
        {"q": "Main"},
        {"q": "park ave"},
    ]:
        result = await listing(client, **params)
        assert path in result and str(market.id) not in result
    assert "No photos match" in await listing(client, status="draft", located="yes")


async def test_default_statuses_exclude_archived_and_hidden(
    client: AsyncClient, draft: Draft, db_session: AsyncSession
) -> None:
    photo, _ = draft
    photo.status = PhotoStatus.ARCHIVED
    hidden = Photograph(municipality_id=TOWN, status=PhotoStatus.HIDDEN_BY_CLAIM)
    db_session.add(hidden)
    await db_session.commit()

    for params in ({}, {"status": ""}, {"status": "unknown"}):
        result = await listing(client, **params)
        assert "0 photos" in result and "No draft, published or unpublished photos." in result
        assert str(photo.id) not in result and str(hidden.id) not in result

    result = await client.get("/photos?status=archived&status=hidden_by_claim")
    assert "2 photos" in result.text
    assert str(photo.id) in result.text and str(hidden.id) in result.text


@pytest.mark.parametrize(
    ("field", "missing"),
    [
        ("capture_date", None),
        ("credit", None),
        ("credit", " \t "),
        ("credit", "\x1f\u00a0"),
        ("rights_status", None),
        ("sharing_confirmed_by", None),
        ("sharing_confirmed_at", None),
    ],
)
async def test_present_day_requirements(
    client: AsyncClient, ready: Draft, db_session: AsyncSession, field: str, missing: str | None
) -> None:
    photo, _ = ready
    path = f"/photos/{photo.id}"
    assert (await upload(client, photo, "present_day", TODAY)).status_code == 303
    asset = await get_version(db_session, "present_day")
    # Simulate an older version that predates the upload form's checks.
    value = getattr(asset, field)
    setattr(asset, field, missing)
    await db_session.commit()

    result = await client.post(path + "/publish")
    assert result.status_code == 422 and "sharing confirmation for image 2" in result.text
    for key in ("any", "present_day"):
        assert path in await listing(client, missing=key)

    setattr(asset, field, value)
    await db_session.commit()
    for key in ("any", "present_day"):
        assert path not in await listing(client, missing=key)
    assert (await client.post(path + "/publish")).status_code == 303


async def test_scope_and_page_links(
    client: AsyncClient, draft: Draft, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(photo_list, "PAGE_SIZE", 1)
    photo, _ = draft
    photo.title = "Depot Z"
    other = await add_municipality(db_session, "dwight")
    db_session.add_all(
        [
            Photograph(title="Depot A", municipality_id=TOWN),
            Photograph(title="Depot B", municipality_id=other.id),
        ]
    )
    await db_session.commit()
    await client.post("/municipality", data={"municipality": ""})
    assert "Depot" not in await listing(client)
    switch = await client.post("/municipality", data={"municipality": str(TOWN)})
    assert switch.status_code == 303
    first = await listing(client, q="Depot", status="draft", sort="title", dir="asc")
    assert "Depot A" in first and "Depot B" not in first and "Depot Z" not in first
    assert 'aria-current="true">Title' in first and "Page 1 of 2" in first
    assert 'role="img" tabindex="0"' in first and "/thumbnail" not in first
    link = re.search(r'href="([^"]+)" rel="next"', first)
    assert link
    second = await client.get("/photos" + unescape(link[1]))
    assert "Depot Z" in second.text and "Page 2 of 2" in second.text
    assert 'value="Depot"' in second.text and 'value="draft" checked' in second.text
    assert 'aria-current="true">Title' in second.text
    assert "Depot Z" in await listing(client, sort="title", dir="desc")
    invalid = await listing(client, sort="badcolumn", dir="sideways", page="abc")
    assert 'name="sort" value="created"' in invalid and "Page 1 of 2" in invalid
    assert 'name="dir" value="desc"' in invalid


async def test_preview(client: AsyncClient, ready: Draft, db_session: AsyncSession) -> None:
    photo, _ = ready
    path = f"/photos/{photo.id}"
    fields = {
        "title": "The station",
        "text": "A **train** <script>alert(1)</script>",
        "date_mode": "range",
        "date_start": "1910",
        "date_end": "1920",
        "date_is_estimate": "1",
        "notes": "Private evidence",
    }
    assert (await save_draft(client, path + "/edit", fields)).status_code == 303
    assert "About 1910\u20131920" not in await listing(client)
    preview = path + "/preview"
    assert preview in (await client.get(path)).text
    page = await client.get(preview)
    assert "About 1910\u20131920" in page.text
    assert page.status_code == 200 and page.headers["cache-control"] == "private, no-store"
    assert "Preview, not public" in page.text and "The station" in page.text
    assert f'src="{path}/original"' in page.text and "Steam train at the station" in page.text
    assert "Town library" in page.text and "Public domain" in page.text
    assert "<strong>train</strong>" in page.text and "<script>alert" not in page.text
    assert "Private evidence" not in page.text
    assert (await client.get("https://theold.town" + preview)).status_code == 404
    user = (await db_session.scalars(select(User))).one()
    user.role = UserRole.REPRESENTATIVE
    user.municipality_id = TOWN
    await db_session.commit()
    assert (await client.get(preview)).status_code == 404
    assert preview not in (await client.get(path)).text
    client.cookies.clear()
    assert "/sign-in" in (await client.get(preview)).headers["location"]


@pytest.mark.parametrize("transition", ["unpublish", "archive"])
async def test_cover(
    client: AsyncClient, ready: Draft, db_session: AsyncSession, transition: str
) -> None:
    photo, _ = ready
    path = f"/photos/{photo.id}"
    assert (await client.post(path + "/publish")).status_code == 303
    assert (await client.get(path + "/preview")).status_code == 404
    other = await add_municipality(db_session, "dwight")
    foreign = Photograph(
        municipality_id=other.id, status=PhotoStatus.PUBLISHED, published_at=utc_now()
    )
    unpublished = Photograph(municipality_id=TOWN)
    db_session.add_all([foreign, unpublished])
    await db_session.commit()
    town = await db_session.get_one(Municipality, TOWN)
    edit = f"/municipalities/{TOWN}"
    page = await client.get(edit)
    assert f'value="{photo.id}"' in page.text and "Untitled photo" in page.text
    assert str(foreign.id) not in page.text and str(unpublished.id) not in page.text

    async def choose(value: str) -> int:
        result = await post_form(client, edit, edit, {**PONTIAC_FORM, "cover_photo_id": value})
        if result.status_code == 400:
            assert "Choose a published photo of this municipality." in result.text
        return result.status_code

    assert await choose(str(photo.id)) == 303 and town.cover_photo_id == photo.id
    assert f'value="{photo.id}" selected' in (await client.get(edit)).text
    for invalid in (foreign.id, unpublished.id, uuid.uuid4(), "bad"):
        assert await choose(str(invalid)) == 400 and town.cover_photo_id == photo.id
    assert await choose("") == 303 and town.cover_photo_id is None
    no_cover = profile_revision((await client.get(edit)).text)
    assert await choose(str(photo.id)) == 303
    stale = await client.post(edit, data={**PONTIAC_FORM, "profile_revision": no_cover})
    assert stale.status_code == 409 and town.cover_photo_id == photo.id
    assert (await client.post(f"{path}/{transition}")).status_code == 303
    assert town.cover_photo_id is None and await choose(str(photo.id)) == 400
