B002: Windows browser test server can hang at shutdown
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/33
Found: 2026-12-15, M1.030

Occurrences:
- 2026-12-15, M1.030. On Windows, all 1,112 tests passed their assertions under coverage. Teardown failed in the map settings and place lookup browser modules.
- The browser-only rerun passed all ten tests but the basemap and map settings servers timed out on shutdown.

Error Lines:
- `Failed: the test server did not shut down within 10 seconds`
- `ConnectionResetError: [WinError 10054]` in the asyncio Proactor transport during map navigation on the first run.

Evidence:
- `tests/e2e/conftest.py` sets the server's exit flag and waits ten seconds for its thread to exit.
- The test Uvicorn configuration leaves the graceful shutdown timeout unset. It can wait indefinitely for connections and tasks before starting application cleanup.

Known:
- Different browser modules are affected across runs. The upload module passed in both runs.

Unknown:
- Whether every timeout involves a reset connection.

Outcome:
- The test fixture gives Uvicorn five seconds to drain connections and tasks, leaving time for application cleanup within the existing ten-second thread join. The thread exit assertion remains in place. Production settings are unchanged.
- All ten Chromium tests and their teardown steps passed under coverage on Windows after the change.
