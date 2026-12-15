import contextlib
import logging
import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
import redis
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

from app.config import Settings, get_settings
from app.db import dispose_engines
from app.jobs import celery_app
from app.jobs.asyncio_support import get_worker_loop
from app.logs import HANDLER_MARK

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TEST_DATABASE_URL = (
    "postgresql+asyncpg://theoldtown:theoldtown@localhost:5432/theoldtown_test"
)


def _test_database_url() -> str:
    """The database the tests use: `TEST_DATABASE_URL` if set (as in CI), otherwise
    `DATABASE_URL` from the developer's `.env` with `_test` added to the name (the
    database `scripts/dev-db-setup.py` makes), otherwise the `.env.example` one."""
    if url := os.environ.get("TEST_DATABASE_URL"):
        return url
    dev_url = dotenv_values(REPO_ROOT / ".env").get("DATABASE_URL")
    if dev_url:
        parsed = make_url(dev_url)
        return parsed.set(database=f"{parsed.database}_test").render_as_string(hide_password=False)
    return DEFAULT_TEST_DATABASE_URL


TEST_DATABASE_URL = _test_database_url()

TEST_ENV = {
    "DATABASE_URL": TEST_DATABASE_URL,
    "REDIS_URL": "redis://localhost:6379/15",
    "SECRET_KEY": "test-secret-key-that-is-long-enough-000000",
    "ALTCHA_HMAC_KEY": "test-altcha-key-that-is-long-enough-000000",
}

# Celery reads its settings once, the first time a job is looked at, and pytest
# looks at every job a test module defines while collecting it, before any fixture
# runs. Set the test values now, so that whenever that happens the broker is the
# test Redis and never the one in the developer's .env.
os.environ.update(TEST_ENV)


@pytest.fixture(scope="session")
def test_database_url() -> str:
    return TEST_DATABASE_URL


@pytest.fixture
def pmtiles() -> str:
    command = get_settings().pmtiles_bin
    found = shutil.which(command)
    if found is None:
        message = f"{command!r} is not installed. Run `python scripts/install-pmtiles.py`."
        if os.environ.get("CI"):
            pytest.fail(message)
        pytest.skip(message)
    return found


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark every test that uses the test database `db`, and every test that uses the
    test Redis `redis`, so `-m "not db and not redis"` skips them."""
    for item in items:
        fixtures = getattr(item, "fixturenames", ())
        if "database_url" in fixtures:
            item.add_marker(pytest.mark.db)
        if "redis_url" in fixtures:
            item.add_marker(pytest.mark.redis)


@pytest.fixture
def redis_url() -> Iterator[str]:
    """The test Redis (database 15 of the local server), emptied before and after.

    Without Redis the test is skipped, except in CI (when `CI` is set), where it
    fails. Skip such tests on purpose with `pytest -m "not redis"`.
    """
    url = TEST_ENV["REDIS_URL"]
    client = redis.Redis.from_url(url)
    try:
        client.ping()
    except redis.RedisError as exc:
        message = f"no Redis at {url}: {exc}"
        if os.environ.get("CI"):
            pytest.fail(message)
        pytest.skip(f"{message}. Start it (see docs/commands.md).")
    client.flushdb()
    try:
        yield url
    finally:
        client.flushdb()
        client.close()


def _dispose_job_engines() -> None:
    # Engines belong to the loop that made them: drop any left by another test's
    # loop, and close the ones the jobs opened on the worker loop.
    with contextlib.suppress(Exception):
        get_worker_loop().run_until_complete(dispose_engines())


@pytest.fixture
def eager_jobs() -> Iterator[None]:
    """Run jobs in the test process, at once, when they are queued.

    Use from synchronous tests: a job runs on the worker loop, which cannot start
    while another loop (an async test's) is running.
    """
    _dispose_job_engines()
    celery_app.conf.task_always_eager = True
    try:
        yield
    finally:
        celery_app.conf.task_always_eager = False
        _dispose_job_engines()


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Give each test a known configuration.

    Runs from an empty folder so the developer's `.env` is not read, clears any
    setting already in the shell environment, then sets the required values.
    """
    monkeypatch.chdir(tmp_path)
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    for name, value in TEST_ENV.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def reset_logging() -> Iterator[None]:
    """Undo `configure_logging` (run by every `create_app`) after each test: its
    handler writes to the stream the test captured, which is closed afterwards."""
    root = logging.getLogger()
    level = root.level
    yield
    for handler in [h for h in root.handlers if getattr(h, HANDLER_MARK, False)]:
        root.removeHandler(handler)
        handler.close()
    root.setLevel(level)
