"""Publication from the admin panel through to worker storage and public queries."""

from datetime import date

import pytest
import pytest_asyncio
from dbsupport import add_municipality
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_photo import _asset
from test_photo_edit import save_draft
from test_photo_placement import SUBJECT, save_placement
from test_photo_upload import TOWN, client
from test_web_images import draft, queue, run_jobs

from app.db import utc_now
from app.models.activity import ActivityAction, ActivityEntry
from app.models.municipality import Municipality, MunicipalityStatus
from app.models.photo import (
    GeographicLocation,
    ImageAsset,
    ImageKind,
    PermissionBasis,
    PermissionScope,
    Photograph,
    PhotoMove,
    PhotoStatus,
)
from app.models.user import User, UserRole
from app.rights import CreativeCommons, RightsStatus
from app.storage import get_storage

__all__ = ["client", "draft", "queue"]
pytestmark = pytest.mark.asyncio
type Draft = tuple[Photograph, ImageAsset]


@pytest_asyncio.fixture
async def ready(client: AsyncClient, draft: Draft) -> Draft:
    photo, _ = draft
    path = f"/photos/{photo.id}"
    fields = {
        "source": "new",
        "source_name": "Town library",
        "alt_text": "Steam train at the station",
        "rights_status": "public_domain",
        "basis": "public_domain",
    }
    assert (await save_draft(client, path + "/edit", fields)).status_code == 303
    assert (await save_placement(client, path + "/placement", SUBJECT)).status_code == 303
    return draft


async def version(db: AsyncSession, draft: Draft, kind: ImageKind) -> ImageAsset:
    photo, original = draft
    asset = _asset(photo, kind, sort_order=1)
    files = get_storage().namespace("pontiac")
    data = await files.get(original.storage_key)
    asset.file_size = len(data)
    await files.put(asset.storage_key, data, content_type=asset.mime_type)
    db.add(asset)
    await db.flush()
    return asset


async def test_publish_earlier_license(
    client: AsyncClient, draft: Draft, db_session: AsyncSession, queue: list[str]
) -> None:
    photo, _ = draft
    path = f"/photos/{photo.id}"
    fields = {
        "source": "new",
        "source_name": "Town library",
        "alt_text": "Steam train at the station",
        "rights_status": "creative_commons",
        "license": "CC-BY-SA-2.0",
        "basis": "open_license",
    }
    assert (await save_draft(client, path + "/edit", fields)).status_code == 303
    reopened = await client.get(path + "/edit")
    assert '<option value="CC-BY-SA-2.0" selected>CC BY-SA 2.0</option>' in reopened.text
    link = '<a href="https://creativecommons.org/licenses/by-sa/2.0/">CC BY-SA 2.0</a>'
    assert link in (await client.get(path + "/preview")).text
    assert (await save_placement(client, path + "/placement", SUBJECT)).status_code == 303
    assert (await client.post(path + "/publish")).status_code == 303
    await run_jobs(queue)
    town = await db_session.get_one(Municipality, TOWN)
    town.status = MunicipalityStatus.PUBLISHED
    town.published_at = utc_now()
    town.cover_photo_id = photo.id
    await db_session.commit()
    for url in ("https://pontiac.theold.town/photos", "https://pontiac.theold.town/"):
        page = await client.get(url)
        assert page.status_code == 200 and link in page.text


async def test_all_problems_together(
    client: AsyncClient, draft: Draft, db_session: AsyncSession, queue: list[str]
) -> None:
    photo, original = draft
    path = f"/photos/{photo.id}"
    photo.sharing_confirmed_at = None
    photo.alt_text = "  "
    await get_storage().namespace("pontiac").delete(original.storage_key)
    await db_session.commit()
    result = await client.post(path + "/publish")
    assert result.status_code == 422 and result.headers["cache-control"] == "private, no-store"
    for field in ("source", "rights-status", "basis", "alt-text"):
        assert f'href="{path}/edit#{field}"' in result.text
    assert f'href="{path}/placement"' in result.text
    assert "right to share" in result.text and "missing or incomplete" in result.text
    assert photo.status == PhotoStatus.DRAFT and photo.published_at is None and not queue
    assert (await db_session.scalars(select(ActivityEntry.action))).all() == [
        ActivityAction.UPLOADED
    ]


@pytest.mark.parametrize(
    ("missing", "problem"),
    [
        ("archival_source_id", "archival source"),
        ("rights_status", "rights status"),
        ("use_permission", "basis"),
        ("basis", "basis"),
        ("sharing_confirmed_by", "right to share"),
        ("sharing_confirmed_at", "right to share"),
        ("alt_text", "alt text"),
        ("subject", "subject"),
        ("move", "finish moving"),
        ("original", "original image"),
        ("private", "missing or incomplete"),
    ],
)
async def test_one_missing_requirement(
    client: AsyncClient,
    ready: Draft,
    db_session: AsyncSession,
    queue: list[str],
    missing: str,
    problem: str,
) -> None:
    photo, original = ready
    if missing == "basis":
        photo.use_permission.basis = None
    elif missing == "subject":
        location = await db_session.get_one(GeographicLocation, photo.id)
        location.subject = None
    elif missing == "move":
        db_session.add(PhotoMove(photograph_id=photo.id, source="previous"))
    elif missing == "original":
        await db_session.delete(original)
    elif missing == "private":
        await (
            get_storage()
            .namespace("pontiac")
            .put(original.storage_key, b"short", content_type="image/webp")
        )
    else:
        setattr(photo, missing, None)
    await db_session.commit()
    result = await client.post(f"/photos/{photo.id}/publish")
    assert result.status_code == 422 and problem in result.text
    assert not photo.is_public and not queue


async def test_grant_details(client: AsyncClient, ready: Draft, db_session: AsyncSession) -> None:
    photo, _ = ready
    path = f"/photos/{photo.id}/publish"
    permission = photo.use_permission
    permission.basis = PermissionBasis.PERMISSION_GRANTED
    permission.granted_by = "  "
    await db_session.commit()
    result = await client.post(path)
    assert (
        result.status_code == 422
        and "who granted" in result.text
        and "date permission" in result.text
    )
    permission.granted_by = "Private owner"
    await db_session.commit()
    result = await client.post(path)
    assert result.status_code == 422 and "date permission" in result.text
    assert "Private owner" not in result.text and "who granted" not in result.text
    permission.granted_on = date(2025, 1, 1)
    await db_session.commit()
    assert (await client.post(path)).status_code == 303


@pytest.mark.parametrize("kind", [ImageKind.RESTORED, ImageKind.COLORIZED])
async def test_altered_versions(
    client: AsyncClient, ready: Draft, db_session: AsyncSession, queue: list[str], kind: ImageKind
) -> None:
    photo, _ = ready
    path = f"/photos/{photo.id}/publish"
    asset = await version(db_session, ready, kind)
    asset.is_ai_generated = True
    await db_session.commit()
    result = await client.post(path)
    assert result.status_code == 422 and "named reviewer" in result.text
    photo.use_permission.scope = PermissionScope.DISPLAY_ONLY
    await db_session.commit()
    result = await client.post(path)
    assert (
        result.status_code == 422
        and "do not allow" in result.text
        and "named reviewer" in result.text
    )
    asset.checked_against_original_by = photo.created_by
    asset.checked_against_original_at = utc_now()
    await db_session.commit()
    assert (await client.post(path)).status_code == 422
    photo.use_permission.scope = None
    photo.rights_status = RightsStatus.CREATIVE_COMMONS
    photo.license = CreativeCommons.BY_ND
    await db_session.commit()
    result = await client.post(path)
    assert result.status_code == 422 and "do not allow" in result.text and not queue
    photo.license = CreativeCommons.BY
    await db_session.commit()
    assert (await client.post(path)).status_code == 303


async def test_every_colorization_needs_label_and_review(
    client: AsyncClient,
    ready: Draft,
    db_session: AsyncSession,
    queue: list[str],
) -> None:
    photo, original = ready
    path = f"/photos/{photo.id}/publish"
    first = await version(db_session, ready, ImageKind.COLORIZED)
    first.is_ai_generated = True
    first.checked_against_original_by = photo.created_by
    first.checked_against_original_at = utc_now()
    second = await version(db_session, ready, ImageKind.COLORIZED)
    await db_session.commit()
    result = await client.post(path)
    assert (
        result.status_code == 422
        and "Label image" in result.text
        and "named reviewer" in result.text
    )
    second.checked_against_original_by = photo.created_by
    second.checked_against_original_at = utc_now()
    await db_session.commit()
    result = await client.post(path)
    assert (
        result.status_code == 422
        and "Label image" in result.text
        and "named reviewer" not in result.text
    )
    second.is_ai_generated = False
    await db_session.commit()
    assert (await client.post(path)).status_code == 303
    assert set(queue) == {str(asset.id) for asset in (original, first, second)}


async def test_private_permission_after_publication(
    client: AsyncClient, ready: Draft, db_session: AsyncSession
) -> None:
    photo, _ = ready
    path = f"/photos/{photo.id}"
    grant = {
        "rights_status": "in_copyright_with_permission",
        "basis": "permission_granted",
        "granted_by": "Station museum",
        "granted_on": "2025-01-01",
        "scope": "display_only",
        "notes": "Private <note>",
    }
    saved = await save_draft(
        client, path + "/edit", grant, files={"documents": ("letter.txt", b"grant")}
    )
    assert saved.status_code == 303
    document = f"{path}/documents/{photo.use_permission.documents[0].id}"
    assert document in (await client.get(path + "/edit")).text
    assert document not in (await client.get(path)).text
    user = (await db_session.scalars(select(User))).one()
    other = await add_municipality(db_session, "dwight")
    for action in ("publish", "unpublish", "archive"):
        assert (await client.post(f"{path}/{action}")).status_code == 303
        page = await client.get(path)
        assert page.status_code == 200 and page.headers["cache-control"] == "private, no-store"
        assert f'href="{document}"' in page.text and "Download letter.txt" in page.text
        assert "Permission granted" in page.text and "Station museum" in page.text
        assert "2025-01-01" in page.text and "Display only" in page.text
        assert "Private &lt;note&gt;" in page.text and "remove_document" not in page.text
        assert (await client.get(path + "/edit")).status_code == 404
        assert (await client.get(document)).content == b"grant"

        user.role = UserRole.REPRESENTATIVE
        user.municipality_id = other.id
        await db_session.commit()
        assert (await client.get(path)).status_code == 404
        assert (await client.get(document)).status_code == 404
        user.municipality_id = TOWN
        await db_session.commit()


@pytest.mark.parametrize("hide", ["unpublish", "archive"])
async def test_publication_and_removal(
    client: AsyncClient, ready: Draft, db_session: AsyncSession, queue: list[str], hide: str
) -> None:
    photo, original = ready
    path = f"/photos/{photo.id}"
    files = get_storage().namespace("pontiac")
    assert path + "/publish" in (await client.get(path)).text
    result = await client.post(path + "/publish")
    assert result.status_code == 303 and result.headers["location"] == path
    assert photo.is_public and photo.published_at and queue == [str(original.id)]
    assert (await client.post(path + "/publish")).status_code == 409
    await run_jobs(queue)
    assert original.web_widths and (await files.size()).public > 0
    page = await client.get(path)
    assert "Photo published." in page.text and path + "/publish" not in page.text
    assert path + "/" + hide in page.text
    confirm = await client.get(path + "/" + hide)
    assert confirm.status_code == 200 and photo.is_public
    assert (await client.post(path + "/" + hide)).status_code == 303
    target = PhotoStatus.UNPUBLISHED if hide == "unpublish" else PhotoStatus.ARCHIVED
    assert photo.status == target and not photo.is_public and not original.derivative_keys
    assert queue == [str(original.id)]
    await run_jobs(queue)
    assert (await files.size()).public == 0 and await files.exists(original.storage_key)
    published, removed = (
        await db_session.scalars(
            select(ActivityEntry)
            .where(
                ActivityEntry.entity_id == photo.id,
                ActivityEntry.action.in_(
                    [ActivityAction.PUBLISHED, ActivityAction.UNPUBLISHED, ActivityAction.ARCHIVED]
                ),
            )
            .order_by(ActivityEntry.created_at)
        )
    ).all()
    assert published.actor_id == removed.actor_id == photo.created_by
    assert published.municipality_id == removed.municipality_id == TOWN
    assert published.before == {"status": "draft", "published_at": None}
    assert published.after == {
        "status": "published",
        "published_at": photo.published_at.isoformat(),
    }
    assert removed.before == {"status": "published"} and removed.after == {"status": target}
    assert removed.action.value == target.value


@pytest.mark.parametrize("status", list(PhotoStatus))
async def test_visibility_and_invalid_actions(
    client: AsyncClient,
    draft: Draft,
    db_session: AsyncSession,
    queue: list[str],
    status: PhotoStatus,
) -> None:
    photo, _ = draft
    photo.status = status
    if status == PhotoStatus.PUBLISHED:
        photo.published_at = utc_now()
    await db_session.commit()
    queue.clear()
    public = status == PhotoStatus.PUBLISHED
    assert photo.is_public is public
    assert (await db_session.scalars(select(Photograph.id).where(Photograph.is_public))).all() == (
        [photo.id] if public else []
    )
    path = f"/photos/{photo.id}"
    page = await client.get(path)
    for action, allowed in (
        ("publish", status == PhotoStatus.DRAFT),
        ("unpublish", public),
        ("archive", status not in (PhotoStatus.ARCHIVED, PhotoStatus.HIDDEN_BY_CLAIM)),
    ):
        url = path + "/" + action
        assert (url in page.text) == allowed
        if not allowed:
            assert (await client.post(url)).status_code == 409
    assert not queue and photo.status == status
    if status in (PhotoStatus.DRAFT, PhotoStatus.UNPUBLISHED):
        assert (await client.post(path + "/archive")).status_code == 303
        assert photo.status == PhotoStatus.ARCHIVED


async def test_scope(client: AsyncClient, ready: Draft, db_session: AsyncSession) -> None:
    photo, _ = ready
    path = f"/photos/{photo.id}"
    user = (await db_session.scalars(select(User))).one()
    other = await add_municipality(db_session, "dwight")
    user.role = UserRole.REPRESENTATIVE
    user.municipality_id = other.id
    await db_session.commit()
    for action in ("publish", "unpublish", "archive"):
        assert (await client.post(path + "/" + action)).status_code == 404
    assert (await client.get(path + "/archive")).status_code == 404
    user.municipality_id = TOWN
    await db_session.commit()
    assert (await client.post(path + "/publish")).status_code == 303
