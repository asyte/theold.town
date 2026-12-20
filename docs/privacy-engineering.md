# Privacy engineering: what is logged, where, and for how long

The Old Town promises visitors that it is free and private: no public accounts, no trackers, no third-party analytics, and no knowledge of where visitors are ([design.md](design.md), Principles). This page lists everything the software records about requests, so that promise can be checked and the privacy policy (M3.010) can be written from it.

Keep this page in step with the code. A change that logs something new, keeps it somewhere new or keeps it for longer must update this page in the same pull request.

## Application logs

Written by the app (`app/logs.py`), one line per event, to standard error. Nothing is written to log files by the app itself.

| Format | When | Set by |
| --- | --- | --- |
| JSON, one object per line | Production (any `BASE_DOMAIN` other than `localhost`) | `LOG_FORMAT=json` |
| Readable text | Development (`BASE_DOMAIN=localhost`) | `LOG_FORMAT=text` |

`LOG_LEVEL` (default `INFO`) sets the least important level that is written.

Every line has the time (UTC), level, logger name, message and **request ID**. The request ID is 16 random hexadecimal characters, made fresh for each request. It identifies one request, never a visitor: it is not stored in a cookie and is not reused. A request ID sent by the client is ignored. The ID is returned in the `X-Request-ID` response header and shown on the error page, so a visitor reporting a problem can quote it and the admin can find the matching lines. Lines written outside a request carry `-`.

### Access log

One line per request (logger `app.access`), for every host:

| Field | Example | Notes |
| --- | --- | --- |
| `method` | `GET` | |
| `host` | `pontiac.theold.town` | The site, as the app understood it. A malformed `Host` header is logged as `-`, not repeated. |
| `path` | `/photos/123` | As sent, still percent-encoded, at most 300 characters. **Never the query string**, which carries search terms, typed place names and other things a visitor typed. |
| `status` | `200` | |
| `duration_ms` | `12.4` | |
| `client_network` | `203.0.113.0/24` | The visitor's network, never their address: IPv4 truncated to /24 (256 addresses), IPv6 to /48. Behind nginx this is the visitor's network, taken from `X-Forwarded-For` (see `app/proxy.py`). |

Not logged on any host: full IP addresses, query strings, request and response bodies (form fields, uploads), cookies, the `User-Agent` and `Referer` headers, and any other header.

The admin host follows the same rules. Full IP addresses on the admin host are recorded only for security events (failed sign-ins and the like), in the `security_event` table (below); they never appear in the access log.

### Errors

An uncaught exception is logged once, at `ERROR` (logger `app.error`), with the request's method, path (no query string) and request ID. The visitor gets the 500 page with the request ID and never sees the traceback or the error message.

Most errors include the full traceback. If an exception chain or group contains a database error, both log formats replace the traceback with the error type and, when available, the PostgreSQL SQLSTATE and constraint name. This also applies to exceptions passed as log message arguments. SQLAlchemy hides bound parameters (`hide_parameters=True` in `app/db.py`), but the driver can repeat a value in its own message. Keep SQL, driver messages and their details out of logs. Pass exceptions to the logger directly so it can recognize them before they become strings.

### Other lines

- uvicorn's server lines (start, stop, workers) go through the same handler and format.
- uvicorn's own access log is switched off by the app, because it records full IP addresses and query strings. Start uvicorn with `--no-access-log` as well (`Procfile.dev` does), so it stays off however the app is started.
- The `httpx` and `httpcore` HTTP clients write only warnings and errors. Their `INFO` lines carry each outgoing request's full URL, which can include query strings and the Google Cloud API keys. The S3 client libraries (`botocore`, `aiobotocore`, `aioboto3`, `aiohttp`, `s3transfer`) are held to warnings too: at `DEBUG` they write request headers and signed URLs.
- Signed URLs for private files (`app/storage/`) carry their signature in the query string, so the access line never records it.
- Code that logs must not log personal data: no email addresses, names, IP addresses, request headers, form values or search terms. Log IDs (a user's or photo's database ID) instead. Put structured values in `extra=` so they become JSON fields.

### Background jobs

The Celery worker and beat (`app/jobs/`) log through the same handler and format. Lines written while a job runs carry `job-` and the first 8 characters of the job's ID where a request's lines carry the request ID. Each job logs when it starts (name, ID, attempt) and finishes (duration), a warning for each retry and an error with the traceback when it fails for good. **Job arguments and return values are never logged**: Celery's own lines for each job carry both (`celery.app.trace` and `celery.worker.strategy`), so the worker switches those loggers off. Job arguments are IDs, not personal data (`app/jobs/__init__.py`).

### Where and for how long

| Environment | Where | Kept for |
| --- | --- | --- |
| Development | The terminal running `scripts/dev-start.py` | Until the terminal is closed |
| Production | Log files on the server, in `/var/log/theoldtown/` (M3.013) | **90 days** in all: the last 24 hours as a plain log file, older days in a compressed archive until day 90, then deleted |

How production logs are kept (set up in M3.013):

- The app's output goes to one plain log file, which holds only the current day.
- Every night logrotate moves that day's file into the archive folder, `/var/log/theoldtown/archive/`, compressed (gzip) at once, with the date in its name.
- Archived days older than 90 days are deleted by the same nightly run. Nothing is kept longer.
- Log files and the archive are readable only by root and the admin's group, not by the app's own system user.
- Logs and the archive stay on the server. They are left out of the off-site backups (M3.012), so deleting them on day 90 deletes every copy.

Logs are not sent to any outside service: no error tracking service, no log hosting.

## What is never recorded

- **Visitor location.** "Nearby photos" (M4.011) and "Find the nearest town" (M5.013) run on the phone; no request contains the location.
- **Where a visitor is, guessed from their IP address.** Not done anywhere (owner decision, 2026-12-12).
- **Place names typed into the homepage search (M5.013) and the map search (M2.006).** They travel in query strings, which are not logged, and are not stored.
- **IP addresses of public visitors** in full, in logs or in the database. Rate limits for public forms (search M2.006, flags M3.006, the contact form M5.022) count requests in memory only.

## Requests to other services

Apart from the server reading basemap builds ([ops/basemap.md](ops/basemap.md)), only one feature asks another service anything, and only for the admin: creating a municipality fetches its outline from the US Census (TIGERweb) or OpenStreetMap (Nominatim). The request carries the place's Census ID or the name the admin typed, and identifies the software (`TheOldTown (+https://theold.town)`), with no cookie or account. The suggestions shown while the admin types come from the site's own database. Details: [ops/places.md](ops/places.md).

## Other places that hold personal data

These belong to later tasks, which must follow this page and update it.

| Where | What | Kept for | Task |
| --- | --- | --- | --- |
| nginx access log | Off (`access_log off;`): the app's access log replaces it, without full IPs or query strings | Not kept | M3.013 |
| nginx error log | Proxy and TLS errors. nginx adds the client's full IP address to each line and its format cannot be changed, so keep it at `warn` or above | 90 days: the last 24 hours plain, then compressed until day 90, as above | M3.013 |
| PostgreSQL server log | Errors only (the default `log_statement = none`), so statement values are not logged | 90 days: the last 24 hours plain, then compressed until day 90, as above | M3.013 |
| Failed-job records (`failed_job` table) | Each background job that failed for good: job name, its arguments, the error message and traceback, attempts, time. For database errors the record holds the same summary as the log and no traceback. Jobs whose arguments may carry personal data are declared `private_args=True`, and their arguments are not stored | 90 days, then deleted by a daily job (`app.jobs.purge_old_failed_jobs`) | M1.011 |
| Accounts (`app_user` table) | The admin and representatives: email address, display name, role, municipality, when they last signed in, and an Argon2id hash of the password (never the password itself; it is not logged either) | Until the account is deleted | M1.013, M1.015 |
| Sessions (`user_session` table) | One row per signed-in session on the admin host: the user, when it started and was last used (updated at most once a minute, or on every authenticated request when `SESSION_IDLE_MINUTES=1`), when it expires, the full IP address it was started from, and a short browser summary such as "Firefox on Windows" (never the full `User-Agent`), the municipality chosen in the admin panel's switcher, and messages waiting to be shown on the next page (such as "Your name and email are saved."). The session token itself is stored only as a hash | Until sign-out, `SESSION_IDLE_MINUTES` (60) without a request, or `SESSION_LIFETIME_HOURS` (12) after sign-in, whichever comes first; the row is deleted then, and a daily job (`app.auth.purge_expired_sessions`) deletes any left over | M1.014, M1.021 |
| Security events (`security_event` table) | One row per sign-in (succeeded or failed) on the admin host, and per password change or reset, sessions ended, and account created, deactivated or activated, on the admin host or by the recovery CLI: the kind, the time, the account (when there is one), the full IP address (none for the CLI) and whether it came from the web or the CLI. For sign-ins, an HMAC of the email typed, keyed with `SECRET_KEY`, so failures for one email can be counted (`app/auth/throttle.py`); never the email itself, even for an unknown one, and never the password. Attempts refused while a wait is due are not recorded | 90 days, then deleted by a daily job (`app.auth.purge_old_security_events`); deleting the account keeps its events, without the account | M1.016 |
| Photo uploads (`photograph`, `image_asset`, private storage) | The confirming account and time, the SHA-256 of the uploaded bytes, dimensions, stored file size and type. The original scan is processed on temporary disk. Only a metadata-free WebP and thumbnail are kept. The browser sends no filename. | Kept with the photo until replaced or deleted. The activity log records the upload. | M1.030 |
| Pending private deletions (`private_file_removal`) | The storage key of each retired image, thumbnail or permission document, including its municipality folder. The key contains no uploaded filename or document contents. | The app tries deletion after the edit commits. The worker retries every five minutes until the file is gone, then clears the key. | B049 |
| Activity log (`activity_entry` table) | One row per content change (upload, edit, publish, unpublish, archive, delete, flag decision): the time, the account that made it (none for the system or the CLI), the municipality, what was changed (its kind and ID), and the changed fields' values before and after. No IP addresses or browser details. Snapshots leave out fields a model marks private (`__activity_exclude__`, such as the password hash), but do hold whatever else the changed record holds, so a user edit records the old and new email or name | Kept, so changes can be reviewed and undone (M5.006); deleting the account keeps its entries, without the account | M1.020 |
| CDN and storage provider | The provider's own request logs for images and tiles | The provider's terms; recorded when chosen | M3.013 |

## Cookies

Only essential cookies, so no consent banner is needed ([design.md](design.md), Policy pages). None is readable by scripts (`HttpOnly`), all are `SameSite=Lax` and host-only (no `Domain`), and none identifies a public visitor.

| Cookie | Hosts | Holds | Lasts | Set by |
| --- | --- | --- | --- | --- |
| `lang` | All sites | The language the visitor chose with the switcher | One year | `app/i18n/web.py` |
| `__Host-session` | Admin host only | A random session token (its hash is in the sessions table) | Until the browser closes; the server ends the session sooner (see above) | `app/auth/sessions.py` |
| `__Host-csrf` | Admin host only | A random value the CSRF token of forms shown before sign-in is tied to; removed at sign-in | Until the browser closes | `app/auth/csrf.py` |

The public sites set no cookie but `lang`, and only when a visitor changes the language. With `BASE_DOMAIN=localhost` (development over plain HTTP) the admin cookies are named `session` and `csrf` and are not `Secure`.

## For the privacy policy (M3.010)

In plain terms:

- Each request to The Old Town is logged with the page asked for (without anything typed into a search), the time, and the visitor's network (the first three parts of an IPv4 address, the first three groups of an IPv6 one). It is not logged with the visitor's full IP address.
- Logs are used to keep the service running and secure, are not shared with anyone, and are deleted after 90 days (after the first day they are kept only in a compressed archive on the server).
- Visitor location is never sent to The Old Town.
- Signed-in staff (the admin and representatives) have their full IP address recorded with security events such as sign-ins and failed sign-ins, kept for 90 days, and with each session they sign in to, until it ends. Anyone trying to sign in to the admin panel has their full IP address recorded the same way, whether or not they have an account.
- The only cookies are essential: the chosen language on every site, and, on the admin panel only, the sign-in session and its form protection.
