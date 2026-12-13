"""Fixtures for tests that use the PostgreSQL test database.

`database_url` prepares the test database once per test run: it removes whatever the
app's role left there, runs every migration and adds the test-only tables. Tests
then take `db_session`, a session inside a transaction that is rolled back
afterwards, so nothing one test writes is seen by the next, even after
`session.commit()`.

The database is the one `scripts/dev-db-setup.py` makes (see `test_database_url` in
`tests/conftest.py`). Without it the database tests are skipped, except in CI (when
`CI` is set), where they fail. Skip them on purpose with `pytest -m "not db"`.
"""

import asyncio
import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from dbsupport import create_support_tables, upgrade
from sqlalchemy import NullPool
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


async def _prepare(url: str) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        try:
            conn = await engine.connect()
        except (OSError, DBAPIError) as exc:
            message = f"no test database at {make_url(url)!r}: {exc}"
            if os.environ.get("CI"):
                pytest.fail(message)
            pytest.skip(f"{message}. Run scripts/dev-db-setup.py (see docs/dev-setup.md).")
        try:
            async with conn.begin():
                # Everything the app's role owns here: tables, types, the test schema
                # and the Alembic version table. Extensions the superuser created stay.
                await conn.exec_driver_sql("DROP OWNED BY CURRENT_USER")
                await conn.run_sync(upgrade)
                await conn.run_sync(create_support_tables)
        finally:
            await conn.close()
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def database_url(test_database_url: str) -> str:
    """The test database's URL, migrated to the latest version. Once per run."""
    url = test_database_url
    name = make_url(url).database or ""
    if not name.endswith("_test"):
        pytest.fail(f"refusing to empty {name!r}: the test database's name must end in _test")
    asyncio.run(_prepare(url))
    return url


@pytest_asyncio.fixture
async def db_session(database_url: str) -> AsyncIterator[AsyncSession]:
    """A session whose work is rolled back after the test.

    `commit()` inside the test only releases a savepoint; the outer transaction is
    never committed.
    """
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            transaction = await conn.begin()
            session = AsyncSession(
                bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
            )
            try:
                yield session
            finally:
                await session.close()
                await transaction.rollback()
    finally:
        await engine.dispose()
