"""The User model against PostgreSQL: case-insensitive email, role and municipality rules."""

import uuid

import pytest
from dbsupport import add_municipality
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User, UserRole


def _admin(email: str = "Admin@Example.org") -> User:
    return User(email=email, display_name="Admin", role=UserRole.ADMIN)


def _representative(municipality_id: uuid.UUID | None) -> User:
    return User(
        email="rep@example.org",
        display_name="Rep",
        role=UserRole.REPRESENTATIVE,
        municipality_id=municipality_id,
    )


async def _rejected(session: AsyncSession, user: User, constraint: str) -> None:
    session.add(user)
    with pytest.raises(IntegrityError) as caught:
        await session.flush()
    assert constraint in str(caught.value.orig)
    await session.rollback()


@pytest.mark.asyncio
async def test_new_user_defaults(db_session: AsyncSession) -> None:
    user = _admin()
    db_session.add(user)
    await db_session.flush()
    db_session.expunge_all()

    stored = (await db_session.scalars(select(User))).one()
    assert stored.email == "Admin@Example.org"  # kept as typed
    assert stored.role is UserRole.ADMIN
    assert stored.municipality_id is None
    assert stored.password_hash is None
    assert stored.is_active is True
    assert stored.last_sign_in_at is None
    assert stored.created_at == stored.updated_at


@pytest.mark.asyncio
async def test_email_unique_ignoring_case(db_session: AsyncSession) -> None:
    db_session.add(_admin("admin@example.org"))
    await db_session.flush()
    await _rejected(db_session, _admin("ADMIN@example.ORG"), "uq_app_user_email_lower")


@pytest.mark.asyncio
async def test_lookup_by_email_ignores_case(db_session: AsyncSession) -> None:
    db_session.add(_admin("Admin@Example.org"))
    await db_session.flush()
    found = await db_session.scalar(select(User).where(User.email_is("admin@EXAMPLE.org")))
    assert found is not None
    assert found.email == "Admin@Example.org"
    assert await db_session.scalar(select(User).where(User.email_is("other@example.org"))) is None


@pytest.mark.asyncio
async def test_representative_without_municipality_is_rejected(db_session: AsyncSession) -> None:
    await _rejected(db_session, _representative(None), "ck_app_user_municipality_matches_role")


@pytest.mark.asyncio
async def test_representative_with_municipality_is_stored(db_session: AsyncSession) -> None:
    municipality_id = (await add_municipality(db_session, "pontiac")).id
    db_session.add(_representative(municipality_id))
    await db_session.flush()
    stored = (await db_session.scalars(select(User))).one()
    assert stored.role is UserRole.REPRESENTATIVE
    assert stored.municipality_id == municipality_id


@pytest.mark.asyncio
async def test_admin_with_municipality_is_rejected(db_session: AsyncSession) -> None:
    admin = _admin()
    admin.municipality_id = uuid.uuid4()
    await _rejected(db_session, admin, "ck_app_user_municipality_matches_role")


@pytest.mark.asyncio
async def test_unknown_role_is_rejected(db_session: AsyncSession) -> None:
    # Plain SQL, since the model accepts only UserRole values.
    with pytest.raises(IntegrityError) as caught:
        await db_session.execute(
            text(
                "INSERT INTO app_user (email, display_name, role)"
                " VALUES ('x@example.org', 'X', 'editor')"
            )
        )
    assert "ck_app_user_role" in str(caught.value.orig)


@pytest.mark.asyncio
async def test_empty_email_is_rejected(db_session: AsyncSession) -> None:
    await _rejected(db_session, _admin(""), "ck_app_user_email_not_empty")


@pytest.mark.asyncio
async def test_representative_of_an_unknown_municipality_is_rejected(
    db_session: AsyncSession,
) -> None:
    await _rejected(
        db_session, _representative(uuid.uuid4()), "fk_app_user_municipality_id_municipality"
    )
