B046: Database exception details can put personal values in application logs
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/124
Found: 2026-12-19, M1.010

Occurrences:
- 2026-12-19, M1.010. Format a database uniqueness error from a temporary test table containing a synthetic email address. Use the application database configuration and both standard log formats.

Error Lines:
- The test value appeared in both the JSON exception field and the text traceback with `hide_parameters=True`.

Evidence before the fix:
- `app/db.py:114-116` enables SQLAlchemy parameter hiding.
- `app/logs.py:126-137,249-252` includes the exception chain and the database driver’s error details in the log.
- `app/admin/account.py:202-214` checks availability separately from the unique email write. Concurrent changes can still reach a constraint error.

Known:
- The PostgreSQL check used a rolled-back temporary table and a synthetic marker. The driver includes the conflicting value in its own error text. The privacy documentation says database values stay out of application logs.

Unknown:
- Whether any production log entries contain personal values. No production logs were inspected.

Outcome:
- Both log formats replace a database exception chain or group with the error type and, when available, SQLSTATE and constraint name. Request IDs stay in the logs. Job retries and failed-job records use the same summary. Updated docs/privacy-engineering.md.
- A concurrent claim on the account email now returns the existing form error with status 400. The update rolls back before any change event is recorded. Unrelated constraint errors still reach the error handler.
- PostgreSQL tests reproduced the leak with a synthetic email in a temporary table and the account error with a stale availability check. Tests cover both log formats, cached tracebacks, wrapped errors, job retries and stored failures.
