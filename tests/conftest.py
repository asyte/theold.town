from collections.abc import Iterator
from pathlib import Path

import pytest

from app.config import Settings, get_settings

TEST_ENV = {
    "DATABASE_URL": "postgresql+asyncpg://theoldtown:theoldtown@localhost:5432/theoldtown_test",
    "REDIS_URL": "redis://localhost:6379/15",
    "SECRET_KEY": "test-secret-key-that-is-long-enough-000000",
    "ALTCHA_HMAC_KEY": "test-altcha-key-that-is-long-enough-000000",
}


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
