B072: Activity entries store a missing before or after as JSON null, not SQL NULL
Status: Open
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

Evidence:
- `app/models/activity.py:22-24`: the model says `before` and `after` are "NULL when there is no "before" (created) or no "after" (deleted)".
- `app/models/activity.py:92-93`: both columns are `JSONB` without `none_as_null=True`, so SQLAlchemy stores Python `None` as the JSON value `null`.
- `app/activity.py:155-163`: `record_activity` passes `before=old` and `after=new`, which are `None` for created and deleted entries.
- `tests/integration/test_activity.py:98` and `:148` check `saved.before is None` and `saved.after is None` in Python, where JSON null and SQL NULL both read back as `None`, so the tests pass.

Known:
- The app's Python code reads both forms the same way (`entry.before or {}` in `app/admin/activity.py:249` and `:308-311`), so no page shows a wrong value today.
- SQL sees the difference. `before IS NULL` finds no created entries, `coalesce(before, ...)` does not replace the value, and the JSONB functions fail on it. Undoing changes (M5.006) and any query that moves work into SQL must handle both forms until this is fixed.
- Activity entries are kept forever, so the rows to correct grow with the log.

Unknown:
- Whether anything outside the app (reports, backups checks) already relies on the JSON null form. Nothing in `app/`, `tests/` or `migrations/` queries either form.

Next Steps:
- Declare both columns `JSONB(none_as_null=True)`, and add a migration that sets `before = NULL WHERE before = 'null'::jsonb` and `after = NULL WHERE after = 'null'::jsonb`. Test with SQL (`IS NULL`), not through the ORM, that a created entry has a NULL `before` and a deleted entry a NULL `after`.
