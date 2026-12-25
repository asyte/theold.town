"""The Municipality model against PostgreSQL: unique subdomains, a storage key that
survives renames, the table's checks and the foreign keys that point at it."""

import uuid
from datetime import UTC, datetime

import pytest
from dbsupport import add_municipality
from geoalchemy2 import WKTElement
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import TextClause

from app.db import SRID
from app.models.activity import ActivityAction, ActivityEntry
from app.models.municipality import (
    Municipality,
    MunicipalityPlan,
    MunicipalityStatus,
    free_storage_key,
)
from app.models.session import UserSession
from app.models.user import User, UserRole

pytestmark = pytest.mark.asyncio


async def _rejected(db: AsyncSession, statement: object, constraint: str) -> None:
    """Run `statement` (a row to add, or SQL) and expect `constraint` to refuse it."""
    with pytest.raises(DBAPIError) as caught:
        if isinstance(statement, Municipality):
            db.add(statement)
            await db.flush()
        else:
            await db.execute(statement)  # type: ignore[call-overload]
    assert constraint in str(caught.value.orig)
    await db.rollback()


async def test_new_municipality_defaults(db_session: AsyncSession) -> None:
    created = await add_municipality(db_session, "pontiac")
    db_session.expunge_all()

    stored = await db_session.get_one(Municipality, created.id)
    assert stored.subdomain == stored.storage_key == "pontiac"
    assert stored.state_or_region == stored.description == ""
    assert stored.plan is MunicipalityPlan.FREE
    assert stored.plan_override is False
    assert stored.status is MunicipalityStatus.DRAFT
    assert stored.languages == ["en"]
    assert stored.default_center is None and stored.default_zoom is None
    assert stored.tile_areas is None and stored.tiles_status is None
    assert stored.published_at is None and stored.archived_at is None
    assert stored.created_at == stored.updated_at


CENTER = "POINT(-88.63 40.88)"
DOWNTOWN = "MULTIPOLYGON(((-88.64 40.87,-88.62 40.87,-88.62 40.89,-88.64 40.89,-88.64 40.87)))"


async def test_geometry_round_trips(db_session: AsyncSession) -> None:
    municipality = await add_municipality(db_session, "pontiac")
    await db_session.execute(
        update(Municipality)
        .where(Municipality.id == municipality.id)
        .values(
            default_center=WKTElement(CENTER, srid=SRID),
            default_zoom=14,
            tile_areas=WKTElement(DOWNTOWN, srid=SRID),
        )
    )
    stored = (
        await db_session.execute(
            select(
                func.ST_AsText(Municipality.default_center),
                func.ST_AsText(Municipality.tile_areas),
                func.ST_SRID(Municipality.tile_areas),
                Municipality.default_zoom,
            )
        )
    ).one()
    assert tuple(stored) == (CENTER, DOWNTOWN, SRID, 14)


async def test_subdomain_is_unique(db_session: AsyncSession) -> None:
    await add_municipality(db_session, "pontiac")
    duplicate = Municipality(
        name="Another Pontiac",
        country="US",
        subdomain="Pontiac",  # lowercased first, so it collides
        storage_key="pontiac-2",
        languages=["en"],
        default_language="en",
    )
    await _rejected(db_session, duplicate, "uq_municipality_subdomain")


async def test_storage_key_does_not_change_when_the_subdomain_is_renamed(
    db_session: AsyncSession,
) -> None:
    municipality = await add_municipality(db_session, "pontiac")
    municipality.subdomain = "pontiac-il"
    await db_session.flush()
    db_session.expunge_all()

    stored = await db_session.get_one(Municipality, municipality.id)
    assert (stored.subdomain, stored.storage_key) == ("pontiac-il", "pontiac")


async def test_the_database_refuses_to_change_a_storage_key(db_session: AsyncSession) -> None:
    municipality = await add_municipality(db_session, "pontiac")
    await _rejected(
        db_session,
        update(Municipality)
        .where(Municipality.id == municipality.id)
        .values(storage_key="elsewhere"),
        "storage key never changes",
    )


async def test_a_free_storage_key_skips_those_still_held_after_a_rename(
    db_session: AsyncSession,
) -> None:
    assert await free_storage_key(db_session, "Pontiac") == "pontiac"
    renamed = await add_municipality(db_session, "pontiac")
    renamed.subdomain = "pontiac-il"
    await db_session.flush()
    assert await free_storage_key(db_session, "pontiac") == "pontiac-2"

    db_session.add(
        Municipality(
            name="Pontiac",
            country="US",
            subdomain="pontiac",
            storage_key=await free_storage_key(db_session, "pontiac"),
            languages=["en"],
            default_language="en",
        )
    )
    await db_session.flush()
    assert await free_storage_key(db_session, "pontiac") == "pontiac-3"
    assert await free_storage_key(db_session, "pontiac-il") == "pontiac-il"


async def test_a_device_name_skips_an_occupied_suffix(db_session: AsyncSession) -> None:
    await add_municipality(db_session, "nul-2")
    assert await free_storage_key(db_session, "NUL") == "nul-3"


async def test_a_long_free_storage_key_stays_a_label(db_session: AsyncSession) -> None:
    long = "a" * 62 + "b"
    await add_municipality(db_session, long)
    key = await free_storage_key(db_session, long)
    assert key == "a" * 61 + "-2"


async def test_key_lookup_includes_suffixes_after_trimming_hyphens(
    db_session: AsyncSession,
) -> None:
    prefix = "a" * 50
    long = prefix + "-" * 11 + "il"
    renamed = await add_municipality(db_session, long)
    renamed.subdomain = "renamed"
    await add_municipality(db_session, prefix + "-2")
    assert await free_storage_key(db_session, long) == prefix + "-3"


def _sql(assignments: str) -> TextClause:
    """An insert of a valid municipality, with `assignments` overriding columns."""
    columns = {
        "name": "'Pontiac'",
        "country": "'US'",
        "subdomain": "'pontiac'",
        "storage_key": "'pontiac'",
        "languages": "ARRAY['en']",
        "default_language": "'en'",
    }
    for assignment in filter(None, assignments.split(";")):
        column, value = assignment.split("=", 1)
        columns[column.strip()] = value.strip()
    names, values = ", ".join(columns), ", ".join(columns.values())
    # The values are this file's own, not input.
    return text(f"INSERT INTO municipality ({names}) VALUES ({values})")  # noqa: S608


async def test_the_valid_row_used_below_is_accepted(db_session: AsyncSession) -> None:
    await db_session.execute(_sql(""))


@pytest.mark.parametrize(
    ("assignments", "constraint"),
    [
        ("subdomain='Pontiac'", "ck_municipality_subdomain_format"),
        ("subdomain='-pontiac'", "ck_municipality_subdomain_format"),
        ("subdomain='ab'", "ck_municipality_subdomain_format"),
        ("storage_key='../x'", "ck_municipality_storage_key_format"),
        ("country='us'", "ck_municipality_country_format"),
        ("name=''", "ck_municipality_name_not_empty"),
        ("languages='{}'", "ck_municipality_default_language_listed"),
        ("default_language='fr'", "ck_municipality_default_language_listed"),
        ("plan='gold'", "ck_municipality_plan"),
        ("status='deleted'", "ck_municipality_status"),
        ("tiles_status='done'", "ck_municipality_tiles_status"),
        ("default_zoom=12", "ck_municipality_default_view_complete"),
        (
            "default_center=ST_SetSRID(ST_MakePoint(-88.6, 40.9), 4326); default_zoom=30",
            "ck_municipality_default_zoom_range",
        ),
        ("status='published'", "ck_municipality_published_at_set"),
        ("status='archived'", "ck_municipality_archived_at_set"),
    ],
)
async def test_the_table_checks_its_values(
    db_session: AsyncSession, assignments: str, constraint: str
) -> None:
    await _rejected(db_session, _sql(assignments), constraint)


async def test_a_published_municipality_has_a_publication_time(db_session: AsyncSession) -> None:
    municipality = await add_municipality(db_session, "pontiac")
    municipality.status = MunicipalityStatus.PUBLISHED
    municipality.published_at = datetime(2026, 12, 14, tzinfo=UTC)
    await db_session.flush()


# Foreign keys from other tables


async def test_a_municipality_with_activity_cannot_be_deleted(db_session: AsyncSession) -> None:
    municipality = await add_municipality(db_session, "pontiac")
    db_session.add(
        ActivityEntry(
            action=ActivityAction.CREATED,
            entity_type="municipality",
            entity_id=municipality.id,
            municipality_id=municipality.id,
        )
    )
    await db_session.flush()
    await _rejected(
        db_session,
        delete(Municipality).where(Municipality.id == municipality.id),
        "fk_activity_entry_municipality_id_municipality",
    )


async def test_activity_for_an_unknown_municipality_is_refused(db_session: AsyncSession) -> None:
    db_session.add(
        ActivityEntry(
            action=ActivityAction.CREATED,
            entity_type="photo",
            entity_id=uuid.uuid4(),
            municipality_id=uuid.uuid4(),
        )
    )
    with pytest.raises(IntegrityError, match="fk_activity_entry_municipality_id_municipality"):
        await db_session.flush()


async def test_a_municipality_with_representatives_cannot_be_deleted(
    db_session: AsyncSession,
) -> None:
    municipality = await add_municipality(db_session, "pontiac")
    db_session.add(
        User(
            email="rep@example.org",
            display_name="Rep",
            role=UserRole.REPRESENTATIVE,
            municipality_id=municipality.id,
        )
    )
    await db_session.flush()
    await _rejected(
        db_session,
        delete(Municipality).where(Municipality.id == municipality.id),
        "fk_app_user_municipality_id_municipality",
    )


async def test_deleting_a_municipality_clears_the_switchers_choice(
    db_session: AsyncSession,
) -> None:
    municipality = await add_municipality(db_session, "pontiac")
    admin = User(email="admin@example.org", display_name="Admin", role=UserRole.ADMIN)
    db_session.add(admin)
    await db_session.flush()
    db_session.add(
        UserSession(
            token_hash=b"\x01" * 32,
            user_id=admin.id,
            expires_at=datetime(2030, 1, 1, tzinfo=UTC),
            municipality_id=municipality.id,
        )
    )
    await db_session.flush()

    await db_session.execute(delete(Municipality).where(Municipality.id == municipality.id))
    db_session.expunge_all()
    assert await db_session.scalar(select(UserSession.municipality_id)) is None
