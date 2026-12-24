B072: Activity entries store a missing before or after as JSON null, not SQL NULL
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/174
Found: 2026-12-22, M1.030

Occurrences:
- 2026-12-22, M1.030. An efficiency check of the activity page. A query that lists each entry's field names in SQL with `jsonb_object_keys(coalesce(before, '{}'))` failed.
- 2026-12-22, M1.030. A created and a deleted entry recorded with `record_activity` on the test database, then read with SQL.
- 2026-12-22, M1.030. A read-only count on the development database.

Error Lines:
- `asyncpg.exceptions.InvalidParameterValueError: cannot call jsonb_object_keys on a scalar`
- Test database, created entry: `before IS NULL` false, `jsonb_typeof(before)` `null`. Deleted entry: `after IS NULL` false, `jsonb_typeof(after)` `null`. `SELECT count(*) FROM activity_entry WHERE before IS NULL` returned 0.
- Development database: all 8 created and 2 uploaded entries have `before` as JSON null, and none has SQL NULL.

Evidence before the fix:
- `app/models/activity.py:22-24`: the model says `before` and `after` are "NULL when there is no "before" (created) or no "after" (deleted)".
- `app/models/activity.py:92-93`: both columns are `JSONB` without `none_as_null=True`, so SQLAlchemy stores Python `None` as the JSON value `null`.
- `app/activity.py:155-163`: `record_activity` passes `before=old` and `after=new`, which are `None` for created and deleted entries.
- `tests/integration/test_activity.py:98` and `:148` check `saved.before is None` and `saved.after is None` in Python, where JSON null and SQL NULL both read back as `None`, so the tests pass.

Impact before the fix:
- The app read both forms the same way (`entry.before or {}` in `app/admin/activity.py:249` and `:308-311`), so the pages displayed the right values.
- In SQL, `before IS NULL` missed created entries, `coalesce(before, ...)` kept the JSON null, and `jsonb_object_keys` failed on it.

Unknown:
- Whether any external reports or backup checks relied on JSON null for a missing snapshot.

Outcome:
- Both columns use `JSONB(none_as_null=True)`. A missing snapshot is SQL NULL. A field with no value inside a snapshot stays JSON null.
- Migration `0ef27ba2718f` corrects existing snapshots that are JSON null. Downgrading leaves the repair in place because the previous app reads SQL NULL correctly and there is no way to identify which rows originally held SQL NULL.
- PostgreSQL returned false for both new `IS NULL` assertions before the fix. The creation and deletion tests now pass, and a migration test checks old upload and deletion entries with null fields inside the snapshots.
