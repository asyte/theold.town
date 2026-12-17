B013: The activity log crashes on an end date of 9999-12-31
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/51
Found: 2026-12-16, M1.020

Occurrences:
- 2026-12-16, M1.020. As an admin, filter the activity log through `9999-12-31` or open `/activity?to=9999-12-31`.

Error Lines:
- `OverflowError: date value out of range` produces HTTP 500.

Evidence before the fix:
- `app/admin/activity.py:118-123,136-140` accepts the maximum Python date.
- `app/admin/activity.py:91-93,222` adds one day to build the exclusive upper bound.

Known:
- Reproduced with the activity route in a local test client. A valid date reaches the filter but the day after it cannot be represented.

Outcome:
- The activity log includes entries through the last microsecond of the selected UTC day. This keeps `9999-12-31` valid without calculating the next day.
- A PostgreSQL integration test reproduced the HTTP 500 before the fix. It now verifies that the maximum timestamp appears and that an ordinary end date includes its last microsecond and excludes the next midnight.
