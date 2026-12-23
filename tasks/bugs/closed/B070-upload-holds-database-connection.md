B070: A photo upload holds a database connection for the whole transfer
Status: Closed
Issue URL: https://github.com/asyte/theold.town/issues/172
Found: 2026-12-22, M1.030

Occurrences:
- 2026-12-22, M1.030. A slow upload to `POST /photos` through the real app on the test database, with `store_image` replaced by a stand-in that reads the stream and then refuses the image. `pg_stat_activity` was read halfway through.
- 2026-12-22, M1.030. Fifteen such uploads at once, then `GET /healthz`.

Error Lines:
- During one upload: `idle in transaction: SELECT municipality.id, municipality.name, ...`, and the route's session reported `in_transaction() == True`. Nothing was idle before or after.
- During fifteen uploads: 15 connections idle in transaction, and `/healthz` answered `503 {"status": "unavailable", "database": false}` after its 3-second timeout. It answered 200 again once the uploads ended.

Evidence before the fix:
- `app/auth/sessions.py:173-195` reads the session and user in the request's database session, and commits only when it deletes an expired session or refreshes `last_seen_at`. Otherwise the transaction stays open for the rest of the request.
- `app/admin/photos.py:434` reads the municipality, and `app/admin/photos.py:459-460` then streams the request body into `store_image` and processes the image. The connection stays checked out, idle in a transaction, until the commit at `app/admin/photos.py:494` or the end of the request.
- `app/db.py:116` uses SQLAlchemy's default pool: 5 connections plus 10 overflow per process, waiting 30 seconds for one before failing.

Impact before the fix:
- An upload can be up to `max_image_bytes` (512 MiB). With no proxy buffering the request body (development, where uvicorn serves directly), one upload on a slow connection holds its connection for minutes.
- While the pool is used up, every request in that process that needs the database waits for the pool's 30-second timeout and then fails, on every host. The health check reported the database as down.
- Starting uploads needs a signed-in account and the CSRF token.
- `_attach_version` (`app/admin/photos.py:347-367`) already checks ownership and rights again under a lock after streaming, so nothing depends on the transaction opened before it.

Production considerations before the fix:
- The pool size and PostgreSQL settings production will use (M3.013). An `idle_in_transaction_session_timeout` would end the connection mid-upload and fail the commit instead.
- Whether production nginx buffers request bodies. Buffering is its default (`proxy_request_buffering on`), and the M3.013 sketch does not change it. With it, the app receives the body at local speed, and each upload holds its connection only for the local transfer and the processing. `prepare_image` took 0.8 to 1.1 s for 24 to 96 MP scans, from a 6000×4000 JPEG to a 275 MiB 12000×8000 TIFF. The pool would then run out only with many uploads at once. Turning buffering off for large uploads would bring back the slow-client case.

Outcome:
- `POST /photos` commits the access checks before reading the body. This returns the connection to the pool during transfer and image processing. The session keeps the loaded user and municipality. The photo, image and activity records still commit together, with the existing locked checks for versions and replacements.
- The integration test streams an original and its replacement in two chunks each. It checks that the request session has no active transaction at the start or halfway through either upload and verifies the saved files and records.
- In a separate check with the app's normal pool and the PostgreSQL test database, 15 uploads paused halfway had zero connections checked out and zero sessions idle in a transaction. `GET /healthz` returned 200. All 15 uploads then returned 303 and saved their photos.
