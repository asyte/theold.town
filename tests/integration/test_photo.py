"""Photograph constraints and relationships on PostgreSQL and PostGIS."""

import hashlib
import uuid
from datetime import date

import pytest
import pytest_asyncio
from dbsupport import add_municipality, downgrade, upgrade
from geoalchemy2 import WKTElement
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import IntegrityError, InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.activity import snapshot
from app.db import SRID
from app.models.municipality import Municipality
from app.models.photo import (
    ArchivalSource,
    DatePrecision,
    DerivativeStatus,
    GeographicLocation,
    ImageAsset,
    ImageKind,
    PermissionBasis,
    PermissionDocument,
    PermissionScope,
    Photograph,
    PhotoMove,
    PhotoStatus,
    SubjectStatus,
    UsePermission,
    WebFileSet,
    derivatives_allowed,
)
from app.models.user import User, UserRole
from app.rights import CreativeCommons, RightsStatus
from app.storage import PrivateKeyError, get_storage

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def photo(db_session: AsyncSession) -> Photograph:
    town = await add_municipality(db_session, "pontiac")
    photo = Photograph(municipality_id=town.id)
    db_session.add(photo)
    await db_session.flush()
    return photo


async def test_draft_and_cover_photo(db_session: AsyncSession, photo: Photograph) -> None:
    assert photo.status is PhotoStatus.DRAFT
    assert photo.subject_status is SubjectStatus.UNKNOWN
    assert photo.date_precision is DatePrecision.UNKNOWN
    assert photo.date_start is photo.date_end is photo.photographer is photo.rights_status is None
    assert photo.created_at == photo.updated_at
    town = await db_session.get_one(Municipality, photo.municipality_id)
    town.cover_photo_id = photo.id
    await db_session.flush()
    await db_session.delete(photo)
    await db_session.flush()
    await db_session.refresh(town)
    assert town.cover_photo_id is None


@pytest.mark.parametrize("table", ["photograph", "image_asset"])
async def test_migrate_licenses(db_session: AsyncSession, photo: Photograph, table: str) -> None:
    connection = await db_session.connection()
    await connection.run_sync(downgrade, "c79991219d46")
    # Reproduce a legacy CC0 version before changing the original's rights.
    asset = _asset(photo, ImageKind.RESTORED, made_by_project=True)
    db_session.add(asset)
    await db_session.flush()
    photo.rights_status = RightsStatus.CREATIVE_COMMONS
    photo.license = CreativeCommons.BY
    await db_session.flush()

    await connection.run_sync(upgrade)
    await db_session.refresh(photo)
    await db_session.refresh(asset)
    assert photo.license is CreativeCommons.BY
    assert asset.license is CreativeCommons.CC0

    record = photo if table == "photograph" else asset
    record.license = CreativeCommons.BY_SA_2_0
    await db_session.flush()
    with pytest.raises(RuntimeError, match=rf"{table} uses license CC-BY-SA-2\.0"):
        await connection.run_sync(downgrade, "c79991219d46")
    await db_session.refresh(record)
    assert record.license is CreativeCommons.BY_SA_2_0


async def test_project_version_by_photo_id(db_session: AsyncSession, photo: Photograph) -> None:
    photo.rights_status = RightsStatus.CREATIVE_COMMONS
    photo.license = CreativeCommons.BY_NC_SA_2_5
    asset = _asset(photo, ImageKind.RESTORED, made_by_project=True)
    db_session.add(asset)
    await db_session.flush()
    assert asset.license == photo.license
    asset.license = CreativeCommons.CC0
    with pytest.raises(ValueError, match="incompatible"):
        await db_session.flush()


async def test_migrate_subject_status(db_session: AsyncSession, photo: Photograph) -> None:
    photo.subject_status = SubjectStatus.GONE
    await db_session.flush()
    connection = await db_session.connection()
    await connection.run_sync(downgrade, "efca060c1543")
    columns = await connection.run_sync(lambda conn: inspect(conn).get_columns("photograph"))
    assert "subject_status" not in {column["name"] for column in columns}
    await connection.run_sync(upgrade)
    await db_session.refresh(photo)
    assert photo.subject_status is SubjectStatus.UNKNOWN
    with pytest.raises(IntegrityError, match="ck_photograph_subjectstatus"):
        await connection.execute(text("UPDATE photograph SET subject_status = 'maybe'"))


async def test_photo_outlives_its_creator(db_session: AsyncSession, photo: Photograph) -> None:
    creator = User(
        role=UserRole.REPRESENTATIVE,
        municipality_id=photo.municipality_id,
        email="user@example.org",
        display_name="Editor",
    )
    source = ArchivalSource(name="State library", identifier="A123")
    db_session.add_all([creator, source])
    await db_session.flush()
    photo.created_by = creator.id
    photo.archival_source_id = source.id
    await db_session.flush()
    await db_session.delete(creator)
    await db_session.flush()
    await db_session.refresh(photo)
    assert photo.created_by is None
    assert photo.municipality_id == creator.municipality_id
    assert photo.archival_source_id == source.id


def _asset(photo: Photograph, kind: ImageKind, **fields: object) -> ImageAsset:
    return ImageAsset(
        photograph_id=photo.id,
        kind=kind,
        storage_key=f"originals/{photo.id}/{uuid.uuid4()}.webp",
        checksum="a" * 64,
        received_width=6000,
        received_height=4000,
        stored_width=2400,
        stored_height=1600,
        mime_type="image/webp",
        file_size=123456,
        **fields,
    )


async def test_migrate_altered_web_checksums(db_session: AsyncSession, photo: Photograph) -> None:
    version = _asset(photo, ImageKind.RESTORED)
    version.derivative_keys = {"320": f"web/{version.id}/320-{'b' * 24}.webp"}
    pending = WebFileSet(
        asset_id=version.id, namespace="pontiac", paths=[f"web/{version.id}/og-{'c' * 24}.jpg"]
    )
    db_session.add_all([version, pending])
    await db_session.flush()
    connection = await db_session.connection()
    await connection.run_sync(downgrade, "59a756dc1fe3")
    await connection.run_sync(upgrade)
    await db_session.refresh(version)
    assert version.matches_upload("b" * 64)
    assert version.matches_upload("c" * 64)
    assert not version.matches_upload("d" * 64)


async def test_migrate_altered_thumbnails(db_session: AsyncSession, photo: Photograph) -> None:
    restored = _asset(photo, ImageKind.RESTORED)
    colorized = _asset(photo, ImageKind.COLORIZED)
    missing = _asset(photo, ImageKind.RESTORED)
    move = PhotoMove(photograph_id=photo.id, source="dwight")
    db_session.add_all([restored, colorized, missing, move])
    await db_session.flush()
    # A move has copied only the restoration to the new municipality.
    for asset, namespace, data in [
        (restored, "pontiac", b"restoration thumbnail"),
        (colorized, "dwight", b"colorization thumbnail"),
    ]:
        files = get_storage().namespace(namespace)
        await files.put(asset.thumbnail_key, data, content_type="image/webp")

    connection = await db_session.connection()
    await connection.run_sync(downgrade, "a410de6c27eb")
    await connection.run_sync(upgrade)
    for version in (restored, colorized, missing):
        await db_session.refresh(version)
    assert restored.matches_upload(hashlib.sha256(b"restoration thumbnail").hexdigest())
    assert colorized.matches_upload(hashlib.sha256(b"colorization thumbnail").hexdigest())
    assert missing.thumbnail_checksum is None
    assert "thumbnail_checksum" not in snapshot(restored)


async def test_unique_original_and_multiple_versions(
    db_session: AsyncSession, photo: Photograph
) -> None:
    original = _asset(photo, ImageKind.ORIGINAL)
    project = _asset(photo, ImageKind.COLORIZED, made_by_project=True, is_ai_generated=True)
    other = _asset(photo, ImageKind.COLORIZED, rights_status=RightsStatus.UNKNOWN, credit="Artist")
    db_session.add_all([original, project, other])
    await db_session.flush()
    await db_session.refresh(project)
    assert project.license is CreativeCommons.CC0
    assert other.license is original.license is None
    assert original.derivative_status is DerivativeStatus.ABSENT
    db_session.add(_asset(photo, ImageKind.ORIGINAL))
    with pytest.raises(IntegrityError, match="uq_image_asset_original"):
        await db_session.flush()


@pytest.mark.parametrize(
    ("precision", "start", "end"),
    [
        ("day", "1905-02-03", "1905-02-03"),
        ("day", "1905-02-03", "1905-05-01"),
        ("month", "1920-02-01", "1920-02-29"),
        ("year", "1901-01-01", "1907-12-31"),
        ("decade", "1920-01-01", "1929-12-31"),
    ],
)
async def test_inclusive_date_ranges(
    db_session: AsyncSession, photo: Photograph, precision: str, start: str, end: str
) -> None:
    photo.date_precision = DatePrecision(precision)
    photo.date_start = date.fromisoformat(start)
    photo.date_end = date.fromisoformat(end)
    photo.date_is_estimate = True
    await db_session.flush()
    await db_session.refresh(photo)
    assert photo.date_is_estimate and photo.date_precision == precision


@pytest.mark.parametrize(
    ("precision", "start", "end"),
    [
        ("day", "1905-05-01", "1905-02-03"),
        ("unknown", "1905-02-03", "1905-02-03"),
        ("year", None, None),
        ("day", "1905-02-03", None),
        ("month", "1920-02-01", "1920-02-28"),
        ("year", "1920-02-01", "1920-12-31"),
        ("decade", "1921-01-01", "1929-12-31"),
        ("decade", "1920-01-01", "1928-12-31"),
    ],
)
async def test_inconsistent_dates_rejected(
    db_session: AsyncSession, photo: Photograph, precision: str, start: str | None, end: str | None
) -> None:
    photo.date_precision = DatePrecision(precision)
    photo.date_start = date.fromisoformat(start) if start else None
    photo.date_end = date.fromisoformat(end) if end else None
    with pytest.raises(IntegrityError, match=r"ck_photograph_(date_bounds|whole_date_units)"):
        await db_session.flush()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("bearing", -1),
        ("bearing", 360),
        ("field_of_view", 9),
        ("field_of_view", 121),
        ("tilt", 91),
        ("accuracy_metres", -1),
    ],
)
async def test_invalid_camera_data(
    db_session: AsyncSession, photo: Photograph, field: str, value: int
) -> None:
    db_session.add(GeographicLocation(photograph_id=photo.id, **{field: value}))
    with pytest.raises(IntegrityError, match="ck_geographic_location_"):
        await db_session.flush()


async def test_migrate_coincident_points_without_linking(
    db_session: AsyncSession, photo: Photograph
) -> None:
    point = WKTElement("POINT(-83.29 42.63)", srid=SRID)
    place = GeographicLocation(photograph_id=photo.id, camera=point, viewing_spot=point)
    db_session.add(place)
    await db_session.flush()
    await db_session.refresh(place)
    original = place.camera
    connection = await db_session.connection()
    await connection.run_sync(downgrade, "224a937b70b6")
    await connection.run_sync(upgrade)
    await db_session.refresh(place)
    assert place.camera == place.viewing_spot == original
    assert place.same_as_camera is False


async def test_ar_ready_in_python_and_queries(db_session: AsyncSession, photo: Photograph) -> None:
    camera = WKTElement("POINT(-83.29 42.63)", srid=SRID)
    place = GeographicLocation(
        photograph_id=photo.id,
        subject=WKTElement("POINT(-83.28 42.64)", srid=SRID),
        viewing_spot=WKTElement("POINT(-83.27 42.65)", srid=SRID),
    )
    db_session.add(place)
    for point, bearing, ready in [
        (None, None, False),
        (None, 0, False),
        (camera, 0, True),
        (camera, 359.9, True),
        (camera, None, False),
    ]:
        place.camera, place.bearing = point, bearing
        assert place.ar_ready is ready
        await db_session.flush()
        await db_session.refresh(place)
        assert place.ar_ready is ready
        assert await db_session.scalar(select(GeographicLocation.ar_ready)) is ready
    assert place.tilt == 0
    assert place.subject.srid == place.camera.srid == place.viewing_spot.srid == SRID
    assert await db_session.scalar(select(func.ST_X(GeographicLocation.subject))) == -83.28


async def test_private_permissions_and_documents(
    db_session: AsyncSession, photo: Photograph
) -> None:
    photo.rights_status = RightsStatus.IN_COPYRIGHT_WITH_PERMISSION
    permission = UsePermission(
        photograph_id=photo.id,
        basis=PermissionBasis.PERMISSION_GRANTED,
        scope=PermissionScope.DISPLAY_AND_DERIVATIVES,
        granted_by="Rights holder",
        granted_on=date(2026, 5, 12),
        notes="Private notes",
        documents=[PermissionDocument(filename=name) for name in ("letter.pdf", "../web/a.eml")],
    )
    db_session.add(permission)
    await db_session.flush()
    db_session.expunge_all()

    public = await db_session.get_one(Photograph, photo.id)
    with pytest.raises(InvalidRequestError, match="lazy='raise'"):
        _ = public.use_permission
    assert public.rights_uri == "http://rightsstatements.org/vocab/InC/1.0/"
    assert "use_permission" not in snapshot(public)
    private = (
        await db_session.scalars(
            select(Photograph).options(
                selectinload(Photograph.use_permission).selectinload(UsePermission.documents)
            )
        )
    ).one()
    assert derivatives_allowed(private)
    assert not {"notes", "granted_by", "granted_on"} & snapshot(private.use_permission).keys()
    files = get_storage().namespace("pontiac")
    documents = private.use_permission.documents
    assert len({doc.storage_key for doc in documents}) == 2
    for doc in documents:
        assert doc.storage_key == f"permissions/{photo.id}/{doc.id}"
        assert "filename" not in snapshot(doc)
        await files.put(doc.storage_key, b"letter", content_type="application/pdf")
        with pytest.raises(PrivateKeyError):
            files.public_url(doc.storage_key)
    await db_session.delete(private)
    await db_session.flush()
    assert await db_session.scalar(select(func.count()).select_from(PermissionDocument)) == 0


@pytest.mark.parametrize(
    ("status", "license"),
    [
        (None, CreativeCommons.BY),
        (RightsStatus.CREATIVE_COMMONS, None),
        (RightsStatus.PUBLIC_DOMAIN, CreativeCommons.BY),
    ],
)
async def test_license_must_match_public_rights(
    db_session: AsyncSession,
    photo: Photograph,
    status: RightsStatus | None,
    license: CreativeCommons | None,
) -> None:
    photo.rights_status, photo.license = status, license
    with pytest.raises(IntegrityError, match="ck_photograph_license_matches_status"):
        await db_session.flush()
