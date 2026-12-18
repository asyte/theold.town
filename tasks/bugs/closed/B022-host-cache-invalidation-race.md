B022: An in-flight lookup can restore stale municipality status after a save
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/60
Found: 2026-12-16, M1.024

Occurrences:
- 2026-12-16, M1.024. Pause a host lookup after it has read a published municipality. Unpublish the municipality and invalidate the cache, then allow the older lookup to finish. Resolve the host again in the same app process.

Error Lines:
- The next request still saw the published status. The controlled sequence made only one database lookup.

Evidence before the fix:
- `app/hosts.py:356-359` clears the existing cache object.
- `app/hosts.py:410-414` retains that object across an awaited lookup and writes the old result back after invalidation.

Known:
- A deterministic asynchronous test reproduced this in one process. The stale entry can remain for the 30-second cache lifetime even in the process that handled the save. The same race can put a stale negative lookup back after creation.

Unknown:
- How often lookups overlap status changes under normal traffic.

Outcome:
- After a save commits, `forget_municipality_hosts` replaces the app's host cache. Lookups already in progress can only write to the old cache.
- Regression tests simulate a save between the database read and the cache write. The next request sees a 404 after unpublishing or a 200 after creating a published municipality. A further request reuses the fresh result. Both cases failed before the fix.
