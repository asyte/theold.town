import logging
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

from app.config import Settings, get_settings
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


@pytest.fixture(scope="session")
def test_database_url() -> str:
    return TEST_DATABASE_URL


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark every test that uses the test database `db`, so `-m "not db"` skips them."""
    for item in items:
        if "database_url" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.db)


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
