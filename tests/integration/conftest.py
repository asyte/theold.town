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

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from dbsupport import prepare_test_database
from sqlalchemy import NullPool
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


@pytest.fixture(scope="session")
def database_url(test_database_url: str) -> str:
    """The test database's URL, migrated to the latest version. Once per run."""
    prepare_test_database(test_database_url)
    return test_database_url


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
