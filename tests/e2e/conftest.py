"""Fixtures for the browser tests: the app served by uvicorn on a free port, on the
admin host `admin.localhost`, against the test database; and Chromium, driven by
Playwright.

Unlike the integration tests, the server commits for real (it runs in its own
thread and event loop), so the database is emptied and migrated again after each
module (`database_url`). The fixtures are per module for that reason.

Install the browser once with `python -m playwright install chromium`. Without it
the browser tests are skipped, except in CI (when `CI` is set), where they fail.
"""

import asyncio
import os
import socket
import sys
import threading
import time
from collections.abc import Callable, Coroutine, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI
from playwright.sync_api import Browser, Error, Locator, Page, expect, sync_playwright
from sqlalchemy import NullPool, delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.auth import passwords
from app.config import Settings
from app.main import create_app
from app.models.user import User, UserRole

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "integration"))
from dbsupport import prepare_test_database

PASSWORD = "copper kettle on the station stove"
EMAIL = "e2e-admin@example.org"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    here = Path(__file__).resolve().parent
    for item in items:
        if here in Path(item.path).resolve().parents:
            item.add_marker(pytest.mark.e2e)


@pytest.fixture(scope="module")
def database_url(test_database_url: str) -> Iterator[str]:
    """The test database, migrated (shared with the integration tests). The server
    commits for real (sign-ins record security events, for example), so after each
    module it is emptied and migrated again, for the tests that run later. In a
    thread, like `run_db`."""
    in_thread(prepare_test_database, test_database_url)
    yield test_database_url
    in_thread(prepare_test_database, test_database_url, again=True)


def in_thread(work: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """`work(*args, **kwargs)` in a thread of its own: Playwright's synchronous API
    keeps an event loop running on this one, so `asyncio.run` cannot run here."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(work, *args, **kwargs).result()


def run_db(url: str, work: Callable[[AsyncSession], Coroutine[Any, Any, None]]) -> None:
    """Run `work` with a session on the test database, and commit (`in_thread`)."""

    async def main() -> None:
        engine = create_async_engine(url, poolclass=NullPool)
        try:
            async with AsyncSession(engine) as session:
                await work(session)
                await session.commit()
        finally:
            await engine.dispose()

    in_thread(asyncio.run, main())


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


@pytest.fixture(scope="module")
def e2e_settings(database_url: str, tmp_path_factory: pytest.TempPathFactory) -> Settings:
    """Settings for the test server, with local storage in a folder of its own."""
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=database_url,
        local_storage_dir=tmp_path_factory.mktemp("storage"),
        redis_url="redis://localhost:6379/15",
        secret_key="test-secret-key-that-is-long-enough-000000",
        altcha_hmac_key="test-altcha-key-that-is-long-enough-000000",
        base_domain="localhost",
    )


@pytest.fixture(scope="module")
def e2e_app(e2e_settings: Settings) -> FastAPI:
    """The app; a test module may add test-only routes to it before the server
    starts (`live_server` is started on first use)."""
    return create_app(e2e_settings)


@pytest.fixture(scope="module")
def live_server(e2e_app: FastAPI) -> Iterator[str]:
    """The admin panel's URL, served by uvicorn in a thread."""
    port = free_port()
    # B002: Chromium can reset a map download on navigation. Bound the wait
    # for connections so lifespan cleanup can run before the 10-second join.
    config = uvicorn.Config(
        e2e_app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=5
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started:
            if time.monotonic() > deadline or not thread.is_alive():
                pytest.fail("the test server did not start")
            time.sleep(0.05)
        yield f"http://admin.localhost:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        if thread.is_alive():
            pytest.fail("the test server did not shut down within 10 seconds")


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    """Chromium, for one test module. Not for the whole run: Playwright's synchronous
    API keeps an event loop running on the main thread until it stops, which would
    break every async test that runs after it."""
    with sync_playwright() as playwright:
        try:
            found = playwright.chromium.launch()
        except Error as exc:
            message = f"Chromium is not installed for Playwright: {exc.message.splitlines()[0]}"
            if os.environ.get("CI"):
                pytest.fail(message)
            pytest.skip(f"{message}. Run `python -m playwright install chromium`.")
        try:
            yield found
        finally:
            found.close()


def assert_centered_label(button: Locator, *, lines: int | None = None) -> None:
    """Check each line horizontally and the full label vertically, in CSS pixels."""
    expect(button).to_be_visible()
    measurements = button.evaluate("""button => {
        const box = button.getBoundingClientRect();
        const text = document.createRange();
        text.selectNodeContents(button);
        const label = text.getBoundingClientRect();
        const zoom = button.currentCSSZoom;
        return {
            height: box.height / zoom,
            y: (label.top + label.bottom - box.top - box.bottom) / (2 * zoom),
            x: [...text.getClientRects()].filter(r => r.width).map(
                r => (r.left + r.right - box.left - box.right) / (2 * zoom)
            ),
        };
    }""")
    assert measurements["height"] >= 44
    assert abs(measurements["y"]) <= 2, measurements
    offsets = measurements["x"]
    assert offsets and all(abs(x) <= 2 for x in offsets), measurements
    if lines is not None:
        assert len(offsets) == lines


def choose_municipality(page: Page, name: str) -> None:
    badge = page.locator(".site-brand__tag")
    badge.click()
    page.get_by_role("menuitemradio", name=name, exact=True).click()
    expect(badge).to_have_text(name)


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    context = browser.new_context()
    try:
        yield context.new_page()
    finally:
        context.close()


@pytest.fixture
def admin_user(database_url: str) -> Iterator[str]:
    """An admin account (its email); deleted afterwards with its sessions."""

    async def add(db: AsyncSession) -> None:
        await db.execute(delete(User).where(User.email == EMAIL))
        db.add(
            User(
                email=EMAIL,
                display_name="Ada Admin",
                role=UserRole.ADMIN,
                password_hash=passwords.hash_password_sync(PASSWORD),
            )
        )

    async def remove(db: AsyncSession) -> None:
        await db.execute(delete(User).where(User.email == EMAIL))

    run_db(database_url, add)
    try:
        yield EMAIL
    finally:
        run_db(database_url, remove)
