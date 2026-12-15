B001: Browser test sign-in can reuse a database connection from another event loop
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/28
Found: 2026-12-15, M1.027

Occurrences:
- 2026-12-15, M1.027
  During `python -m pytest --cov` on Windows, sign-in for the first map settings browser test returned HTTP 500. Both tests in the file passed on a focused rerun.

Error Lines:
- `RuntimeError: Task ... got Future ... attached to a different loop`
- `POST /sign-in` returned HTTP 500 during fixture setup.

Evidence before the fix:
- `tests/e2e/conftest.py` runs each module's Uvicorn server in its own thread.
- `app/db.py` caches async engines and session factories by database URL. The failure occurred during SQLAlchemy's asyncpg connection checkout and ping.
- `tests/e2e/test_map_settings_browser.py` first failed in its existing sign-in fixture, before it reached map settings.

Reproduction:
- Tracing all four browser modules showed normal shutdown on that run. The timing of the original failed sign-in remains unknown.
- In `tests/integration/test_database.py`, querying PostgreSQL on a second event loop while the first loop's connection was pooled reproduced the same exception on checkout.

Outcome:
- Each event loop now caches its own engine and session factory per database URL. Shutdown disposes only that loop's pools, even when the app lifespan exits with an exception.
- The browser fixture checks that Uvicorn stops within its shutdown timeout. The regression test checks that two loops use different PostgreSQL connections and that closing one pool leaves the other connection reusable.
