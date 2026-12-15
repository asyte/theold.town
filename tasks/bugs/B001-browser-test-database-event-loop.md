B001: Browser test sign-in can reuse a database connection from another event loop
Status: Open
Issue URL: https://github.com/asyte/theold.town/issues/28
Found: 2026-12-15, M1.027

Occurences:
- 2026-12-15, M1.027
  During `python -m pytest --cov` on Windows, sign-in for the first map settings browser test returned HTTP 500. Both tests in the file passed on a focused rerun.

Error Lines:
- `RuntimeError: Task ... got Future ... attached to a different loop`
- `POST /sign-in` returned HTTP 500 during fixture setup.

Evidence:
- `tests/e2e/conftest.py` runs each module's Uvicorn server in its own thread.
- `app/db.py` caches async engines and session factories by database URL. The failure occurred during SQLAlchemy's asyncpg connection checkout and ping.
- `tests/e2e/test_map_settings_browser.py` first failed in its existing sign-in fixture, before it reached map settings.

Known:
- The browser session failed before the tile job ran. The exception appeared in the full suite and passed on a focused rerun.

Unknown:
- Which shutdown or startup path leaves a pooled connection available to the next event loop.

Next Steps:
- Run the browser modules back to back while tracing which loop creates, checks out and disposes each engine. Keep each live server's database connections on its own loop.
